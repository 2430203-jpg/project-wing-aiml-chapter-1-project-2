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
#include "HAL/FileManager.h"
#include "Misc/FileHelper.h"
#include "CollisionQueryParams.h"
#include "Engine/World.h"
#include "Core/AeroDatasetManifest.h"
#include "Disaster/AeroDisasterSubsystem.h"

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
			const FString& InDirectory, const FString& InName, TSharedPtr<FAeroFlightReport> InReport, const FString& InSensor,
			const FString& InLabelPath, const FString& InLabelText)
			: Image(MoveTemp(InImage)), Record(MoveTemp(InRecord)), Directory(InDirectory), Name(InName),
			  Report(MoveTemp(InReport)), Sensor(InSensor), LabelPath(InLabelPath), LabelText(InLabelText) {}

		bool RunTask() override
		{
			if (!Image->RunTask())
			{
				OnAbandoned();
				return false;
			}
			if (Report) Report->CompleteCamera(Sensor, true);
			if (!LabelPath.IsEmpty())
			{
				// Written even when empty: a frame containing no hazard is a verified negative, and a
				// missing file would be indistinguishable from a label that was never produced.
				IFileManager::Get().MakeDirectory(*FPaths::GetPath(LabelPath), true);
				FFileHelper::SaveStringToFile(LabelText, *LabelPath, FFileHelper::EEncodingOptions::ForceUTF8WithoutBOM);
			}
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
		FString LabelPath, LabelText;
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
	const FString LabelPath = FPaths::Combine(Directory, Name + TEXT(".txt"));
	FString LabelText;
	TSharedPtr<FJsonObject> Record;
	if (bWriteAnnotations)
	{
		Record = AeroRecord::BuildBaseRecord(this, SimulationSeconds);
		TSharedRef<FJsonObject> Camera = MakeShared<FJsonObject>();
		const double TanHalfHorizontal = FMath::Tan(FMath::DegreesToRadians(static_cast<double>(FOVAngle) * 0.5));
		Camera->SetNumberField(TEXT("width"), ResolutionX);
		Camera->SetNumberField(TEXT("height"), ResolutionY);
		Camera->SetNumberField(TEXT("fov_deg"), FOVAngle);
		// Pinhole intrinsics, so a consumer can project ground truth into the frame without guessing at
		// this camera's model. FOVAngle is horizontal, which is the convention SceneCaptureComponent2D uses.
		Camera->SetNumberField(TEXT("fx_px"), (ResolutionX * 0.5) / TanHalfHorizontal);
		Camera->SetNumberField(TEXT("fy_px"), (ResolutionY * 0.5) / (TanHalfHorizontal * (static_cast<double>(ResolutionY) / ResolutionX)));
		Camera->SetNumberField(TEXT("cx_px"), ResolutionX * 0.5);
		Camera->SetNumberField(TEXT("cy_px"), ResolutionY * 0.5);
		Record->SetObjectField(TEXT("camera"), Camera);
		AddSensorFields(Record.ToSharedRef(), SimulationSeconds);
		if (bExport)
		{
			Record->SetStringField(TEXT("frame_file"), Name + TEXT(".png"));
			if (bWriteYoloLabels)
			{
				// Built now, not when the pixel readback lands: the boxes must describe the instant this
				// frame was rendered, and by readback time the airframe and the hazards have moved on.
				LabelText = BuildImageAnnotations(Record.ToSharedRef(), LabelPath);
			}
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
			[Queue, Image, Record, Directory, Name, Report, Sensor = SensorName, LabelPath, LabelText](TUniquePtr<FImagePixelData> Pixels)
			{
				if (Pixels && Pixels->GetType() == EImagePixelType::Color)
				{
					Image->PixelData = MoveTemp(Pixels);
					if (Queue->Enqueue(MakeUnique<FAnnotatedFrame>(Image, Record, Directory, Name, Report, Sensor, LabelPath, LabelText), false).IsValid())
					{
						return;
					}
				}
				FAnnotatedFrame(Image, Record, Directory, Name, Report, Sensor, LabelPath, LabelText).OnAbandoned();
			});
	}
	RegisterSample(SimulationSeconds);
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

bool UAeroRgbCameraComponent::ProjectToImage(const FVector& WorldPoint, FVector2D& OutNormalised) const
{
	if (!SceneCapture || ResolutionX <= 0 || ResolutionY <= 0)
	{
		return false;
	}

	// Camera space: +X along the optical axis, +Y to the right, +Z up.
	const FVector Local = SceneCapture->GetComponentTransform().InverseTransformPosition(WorldPoint);
	if (Local.X <= 1.0)
	{
		// At or behind the near plane: the perspective divide there means nothing.
		return false;
	}

	const double TanHalfHorizontal = FMath::Tan(FMath::DegreesToRadians(static_cast<double>(FOVAngle) * 0.5));
	const double TanHalfVertical = TanHalfHorizontal * (static_cast<double>(ResolutionY) / static_cast<double>(ResolutionX));

	OutNormalised.X = ((Local.Y / Local.X) / TanHalfHorizontal) * 0.5 + 0.5;
	// Image rows run down, world +Z runs up.
	OutNormalised.Y = 0.5 - ((Local.Z / Local.X) / TanHalfVertical) * 0.5;

	return OutNormalised.X >= 0.0 && OutNormalised.X <= 1.0
		&& OutNormalised.Y >= 0.0 && OutNormalised.Y <= 1.0;
}

FString UAeroRgbCameraComponent::BuildImageAnnotations(TSharedRef<FJsonObject> Record, const FString& LabelPath) const
{
	TArray<TSharedPtr<FJsonValue>> Entries;
	FString LabelText;

	UWorld* World = GetWorld();
	const UAeroDisasterSubsystem* Disasters = World ? World->GetSubsystem<UAeroDisasterSubsystem>() : nullptr;
	if (!World || !Disasters)
	{
		Record->SetStringField(TEXT("annotation_status"), TEXT("no_disaster_subsystem"));
		return LabelText;
	}

	TArray<FAeroDisasterInstance> Instances;
	Disasters->GetInstances(Instances);

	const FVector CameraLocation = GetComponentLocation();
	int32 VisibleCount = 0;

	for (const FAeroDisasterInstance& Instance : Instances)
	{
		if (Instance.Phase == EAeroDisasterPhase::Idle || Instance.Phase == EAeroDisasterPhase::Terminated)
		{
			continue;
		}

		const int32 ClassIndex = AeroDataset::GetLabelClassIndex(Instance.DisasterType);
		if (ClassIndex == INDEX_NONE)
		{
			continue;
		}

		const double RadiusCm = FMath::Max(static_cast<double>(Instance.AffectedRadiusCm), 100.0);

		// Silhouette proxy: the footprint ring at ground level and the same ring one footprint radius up.
		// Two rings bracket the flame body and the smoke column without needing per-vertex geometry.
		double MinX = 1.0;
		double MinY = 1.0;
		double MaxX = 0.0;
		double MaxY = 0.0;
		bool bInFrame = false;

		for (int32 Ring = 0; Ring < 2; ++Ring)
		{
			const double RingZ = Instance.Origin.Z + (Ring == 0 ? 0.0 : RadiusCm);
			for (int32 Step = 0; Step < 8; ++Step)
			{
				const double Angle = (2.0 * PI * Step) / 8.0;
				const FVector Point(
					Instance.Origin.X + FMath::Cos(Angle) * RadiusCm,
					Instance.Origin.Y + FMath::Sin(Angle) * RadiusCm,
					RingZ);

				FVector2D Normalised;
				if (!ProjectToImage(Point, Normalised))
				{
					continue;
				}

				bInFrame = true;
				MinX = FMath::Min(MinX, Normalised.X);
				MinY = FMath::Min(MinY, Normalised.Y);
				MaxX = FMath::Max(MaxX, Normalised.X);
				MaxY = FMath::Max(MaxY, Normalised.Y);
			}
		}

		if (!bInFrame)
		{
			continue;
		}

		// A hazard beyond a ridge still projects into the frame but is not in the picture. The trace stops
		// just short of the footprint so the ground the hazard stands on cannot occlude it against itself.
		const FVector Centre = Instance.Origin + FVector(0.0, 0.0, RadiusCm * 0.5);
		const FVector TraceEnd = CameraLocation + (Centre - CameraLocation) * 0.98;
		FHitResult Hit;
		FCollisionQueryParams Query(SCENE_QUERY_STAT(AeroAnnotationOcclusion), false, GetOwner());
		const bool bOccluded = World->LineTraceSingleByChannel(Hit, CameraLocation, TraceEnd, ECC_Visibility, Query);

		const double BoxLeft = FMath::Clamp(MinX, 0.0, 1.0);
		const double BoxTop = FMath::Clamp(MinY, 0.0, 1.0);
		const double BoxWidth = FMath::Clamp(MaxX, 0.0, 1.0) - BoxLeft;
		const double BoxHeight = FMath::Clamp(MaxY, 0.0, 1.0) - BoxTop;

		TSharedRef<FJsonObject> Entry = MakeShared<FJsonObject>();
		Entry->SetStringField(TEXT("instance_id"), Instance.InstanceId);
		Entry->SetStringField(TEXT("disaster_type"), AeroDisasterNames::TypeToName(Instance.DisasterType));
		Entry->SetNumberField(TEXT("label_class_index"), ClassIndex);
		Entry->SetStringField(TEXT("disaster_phase"), AeroDisasterNames::PhaseToName(Instance.Phase));
		Entry->SetNumberField(TEXT("severity"), Instance.Severity);
		Entry->SetNumberField(TEXT("distance_to_camera_cm"), FVector::Dist(CameraLocation, Centre));
		Entry->SetBoolField(TEXT("occluded"), bOccluded);
		Entry->SetNumberField(TEXT("bbox_x_center"), BoxLeft + BoxWidth * 0.5);
		Entry->SetNumberField(TEXT("bbox_y_center"), BoxTop + BoxHeight * 0.5);
		Entry->SetNumberField(TEXT("bbox_width"), BoxWidth);
		Entry->SetNumberField(TEXT("bbox_height"), BoxHeight);
		Entries.Add(MakeShared<FJsonValueObject>(Entry));

		// Only a hazard the optics can actually reach becomes a label. An occluded one stays in the
		// record so the omission is auditable rather than silent.
		if (!bOccluded && BoxWidth > 0.0 && BoxHeight > 0.0)
		{
			LabelText += FString::Printf(TEXT("%d %.6f %.6f %.6f %.6f\n"),
				ClassIndex,
				BoxLeft + BoxWidth * 0.5,
				BoxTop + BoxHeight * 0.5,
				BoxWidth,
				BoxHeight);
			++VisibleCount;
		}
	}

	Record->SetStringField(TEXT("annotation_format"), TEXT("yolo_v1_class_xc_yc_w_h_normalised"));
	Record->SetStringField(TEXT("occlusion_method"), TEXT("footprint_centre_line_trace"));
	Record->SetNumberField(TEXT("hazards_in_scene"), Instances.Num());
	Record->SetNumberField(TEXT("hazards_in_frame"), Entries.Num());
	Record->SetNumberField(TEXT("hazards_visible"), VisibleCount);
	Record->SetArrayField(TEXT("annotations"), Entries);
	Record->SetStringField(TEXT("label_file"), FPaths::GetCleanFilename(LabelPath));
	return LabelText;
}
