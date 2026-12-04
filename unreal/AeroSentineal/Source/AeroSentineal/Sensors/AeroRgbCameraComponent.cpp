// Copyright AeroSentinel. All Rights Reserved.
#include "Sensors/AeroRgbCameraComponent.h"

#include "Components/SceneCaptureComponent2D.h"
#include "Core/AeroLog.h"
#include "Dom/JsonObject.h"
#include "Drone/AeroDronePawn.h"
#include "Drone/AeroFlightReport.h"
#include "Engine/TextureRenderTarget2D.h"
#include "HAL/IConsoleManager.h"
#include "ImageWriteQueue.h"
#include "ImageWriteTask.h"
#include "Misc/CoreDelegates.h"
#include "Misc/Paths.h"
#include "Modules/ModuleManager.h"
#include "RenderGraphBuilder.h"
#include "RenderGraphUtils.h"
#include "RHIGPUReadback.h"
#include "Sensors/AeroRecordWriter.h"

namespace
{
	TAutoConsoleVariable<int32> CameraFrames(TEXT("aero.CameraFrames"), 1,
		TEXT("Render RGB and thermal camera frames. 0 keeps sensor annotations and skips the extra scene renders."));

	// CaptureScene queued the scene at sensor time. Copy it now, then map the
	// staging texture only after the GPU fence signals on a later render frame.
	void ReadCameraPixels(FTextureRenderTargetResource* Target,
		TFunction<void(TUniquePtr<FImagePixelData>)> OnReady)
	{
		ENQUEUE_RENDER_COMMAND(AeroCopyCamera)(
			[Target, OnReady = MoveTemp(OnReady)](FRHICommandListImmediate& Commands) mutable
			{
				const FTextureRHIRef Texture = Target->GetRenderTargetTexture();
				if (!Texture || Texture->GetFormat() != PF_B8G8R8A8)
				{
					OnReady(nullptr);
					return;
				}
				const FIntPoint Size = Texture->GetDesc().Extent;
				const auto Readback = MakeShared<FRHIGPUTextureReadback>(TEXT("AeroCamera"));
				FRDGBuilder Graph(Commands);
				AddEnqueueCopyPass(Graph, &Readback.Get(), RegisterExternalTexture(Graph, Texture, TEXT("AeroCamera")));
				Graph.Execute();
				const auto Handle = MakeShared<FDelegateHandle>();
				*Handle = FCoreDelegates::OnEndFrameRT.AddLambda([Readback, Size, Handle, OnReady = MoveTemp(OnReady)]()
				{
					if (!Readback->IsReady()) return;
					int32 Pitch = 0, Height = 0;
					const FColor* Source = static_cast<const FColor*>(Readback->Lock(Pitch, &Height));
					TUniquePtr<FImagePixelData> Result;
					if (Source && Pitch >= Size.X && Height >= Size.Y)
					{
						TArray64<FColor> Pixels;
						Pixels.SetNumUninitialized(static_cast<int64>(Size.X) * Size.Y);
						for (int32 Y = 0; Y < Size.Y; ++Y)
						{
							FMemory::Memcpy(Pixels.GetData() + Y * Size.X, Source + Y * Pitch, Size.X * sizeof(FColor));
						}
						Result = MakeUnique<TImagePixelData<FColor>>(Size, MoveTemp(Pixels));
					}
					if (Source) Readback->Unlock();
					OnReady(MoveTemp(Result));
					FCoreDelegates::OnEndFrameRT.Remove(*Handle);
				});
			});
	}

	// All UObject-derived values have already been snapshotted. The queue owns this task across EndPlay.
	class FAnnotatedFrame final : public IImageWriteTaskBase
	{
	public:
		FAnnotatedFrame(TSharedRef<FImageWriteTask> InImage, TSharedPtr<FJsonObject> InRecord,
			const FString& InDirectory, const FString& InName, TSharedPtr<FAeroFlightReport> InReport, const FString& InSensor)
			: Image(MoveTemp(InImage)), Record(MoveTemp(InRecord)), Directory(InDirectory), Name(InName),
			  Report(MoveTemp(InReport)), Sensor(InSensor) {}

		bool RunTask() override
		{
			if (!Image->RunTask())
			{
				OnAbandoned();
				return false;
			}
			if (Report) Report->CompleteCamera(Sensor, true);
			return !Record || !AeroRecord::SaveRecord(Record.ToSharedRef(), Directory, Name).IsEmpty();
		}

		void OnAbandoned() override
		{
			UE_LOG(LogAeroSentinel, Warning, TEXT("Abandoned camera export %s"), *Image->Filename);
			if (Report) Report->CompleteCamera(Sensor, false);
			if (Record)
			{
				Record->RemoveField(TEXT("frame_file"));
				Record->SetStringField(TEXT("frame_status"), TEXT("export_failed"));
				AeroRecord::SaveRecordAsync(Record.ToSharedRef(), Directory, Name);
			}
		}

	private:
		TSharedRef<FImageWriteTask> Image;
		TSharedPtr<FJsonObject> Record;
		FString Directory, Name;
		TSharedPtr<FAeroFlightReport> Report;
		FString Sensor;
	};
}

UAeroRgbCameraComponent::UAeroRgbCameraComponent()
{
	SensorName = TEXT("RGB");
	CaptureIntervalSimSeconds = 5.0f;
	SceneCapture = CreateDefaultSubobject<USceneCaptureComponent2D>(TEXT("SceneCapture"));
	SceneCapture->SetupAttachment(this);
	SceneCapture->bCaptureEveryFrame = false;
	SceneCapture->bCaptureOnMovement = false;
	SceneCapture->CaptureSource = ESceneCaptureSource::SCS_FinalColorLDR;
	SceneCapture->FOVAngle = FOVAngle;
}

void UAeroRgbCameraComponent::BeginPlay()
{
	Super::BeginPlay();
	RenderTarget = NewObject<UTextureRenderTarget2D>(this, TEXT("RT_Rgb"));
	// Encode in display space before 8-bit quantization to preserve dark foliage detail.
	RenderTarget->RenderTargetFormat = ETextureRenderTargetFormat::RTF_RGBA8_SRGB;
	RenderTarget->ClearColor = FLinearColor::Black;
	RenderTarget->InitAutoFormat(ResolutionX, ResolutionY);
	RenderTarget->UpdateResourceImmediate(true);
	SceneCapture->TextureTarget = RenderTarget;
	SceneCapture->FOVAngle = FOVAngle;
	// The sensor mounts at the airframe origin. Keep the vehicle out of its own optics.
	SceneCapture->HiddenActors.AddUnique(GetOwner());
}

void UAeroRgbCameraComponent::CaptureSample(double SimulationSeconds)
{
	PendingImages.RemoveAll([](const TWeakPtr<FImageWriteTask>& Image) { return !Image.IsValid(); });
	const bool bRender = CameraFrames.GetValueOnGameThread() != 0 && SceneCapture && RenderTarget;
	const bool bExport = bRender && bWriteFramesToDisk && PendingImages.Num() < 2;
	const auto* Drone = Cast<AAeroDronePawn>(GetOwner());
	const auto Report = Drone ? Drone->GetFlightReport() : nullptr;
	if (Report)
	{
		if (bExport) Report->QueueCamera(SensorName);
		else if (!bWriteFramesToDisk || CameraFrames.GetValueOnGameThread() == 0) Report->SkipCamera(SensorName, TEXT("disabled"));
		else if (!bRender) Report->SkipCamera(SensorName, TEXT("no_render_target"));
		else Report->SkipCamera(SensorName, TEXT("backpressure"));
	}
	if (bRender && (!bWriteFramesToDisk || bExport))
	{
		SceneCapture->CaptureScene();
	}

	const FString Directory = AeroRecord::BuildSensorDirectory(this);
	const FString Name = AeroRecord::BuildBaseFileName(this);
	TSharedPtr<FJsonObject> Record;
	TSharedPtr<const FJsonObject> Measurement;
	if (bWriteAnnotations)
	{
		Record = AeroRecord::BuildBaseRecord(this, SimulationSeconds);
		TSharedRef<FJsonObject> Camera = MakeShared<FJsonObject>();
		Camera->SetNumberField(TEXT("width"), ResolutionX);
		Camera->SetNumberField(TEXT("height"), ResolutionY);
		Camera->SetNumberField(TEXT("fov_deg"), FOVAngle);
		Record->SetObjectField(TEXT("camera"), Camera);
		AddSensorFields(Record.ToSharedRef(), SimulationSeconds);
		const TSharedPtr<FJsonObject>* Thermal = nullptr;
		if (Record->TryGetObjectField(TEXT("thermal"), Thermal))
		{
			Measurement = *Thermal;
		}
		if (bExport)
		{
			Record->SetStringField(TEXT("frame_file"), Name + TEXT(".png"));
		}
		else
		{
			Record->SetStringField(TEXT("frame_status"), bRender && bWriteFramesToDisk
				? TEXT("backpressure") : TEXT("disabled"));
			AeroRecord::SaveRecordAsync(Record.ToSharedRef(), Directory, Name);
		}
	}

	if (bExport)
	{
		IImageWriteQueue* Queue = &FModuleManager::LoadModuleChecked<IImageWriteQueueModule>(
			TEXT("ImageWriteQueue")).GetWriteQueue();
		TSharedRef<FImageWriteTask> Image = MakeShared<FImageWriteTask>();
		Image->Format = EImageFormat::PNG;
		Image->Filename = FPaths::Combine(Directory, Name + TEXT(".png"));
		ConfigureFrame(*Image);
		PendingImages.Add(Image);
		ReadCameraPixels(RenderTarget->GameThread_GetRenderTargetResource(),
			[Queue, Image, Record, Directory, Name, Report, Sensor = SensorName](TUniquePtr<FImagePixelData> Pixels)
			{
				if (Pixels && Pixels->GetType() == EImagePixelType::Color)
				{
					Image->PixelData = MoveTemp(Pixels);
					if (Queue->Enqueue(MakeUnique<FAnnotatedFrame>(Image, Record, Directory, Name, Report, Sensor), false).IsValid())
					{
						return;
					}
				}
				FAnnotatedFrame(Image, Record, Directory, Name, Report, Sensor).OnAbandoned();
			});
	}
	RegisterSample(SimulationSeconds, MoveTemp(Measurement));
}

void UAeroRgbCameraComponent::ConfigureFrame(FImageWriteTask& Image) const
{
	// Preserve the render target's transfer function through staging and PNG encoding.
	Image.PixelPreProcessors.Add([bSourceSRGB = RenderTarget->IsSRGB()](FImagePixelData* Pixels)
	{
		Pixels->SetSRGB(bSourceSRGB);
	});
	Image.AddPreProcessorToSetAlphaOpaque();
}
