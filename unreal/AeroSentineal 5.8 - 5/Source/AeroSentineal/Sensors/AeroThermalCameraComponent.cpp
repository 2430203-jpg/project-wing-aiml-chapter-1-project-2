// Copyright AeroSentinel. All Rights Reserved.

#include "Sensors/AeroThermalCameraComponent.h"

#include "Dom/JsonObject.h"
#include "Engine/World.h"
#include "ImageWriteTask.h"
#include "Kismet/GameplayStatics.h"
#include "Sensors/AeroRecordWriter.h"
#include "World/AeroWeatherDirector.h"

UAeroThermalCameraComponent::UAeroThermalCameraComponent()
{
	SensorName = TEXT("Thermal");

	// Same cadence as the RGB channel so a thermal frame and an RGB frame of the same instant pair up.
	CaptureIntervalSimSeconds = 5.0f;

	ResolutionX = 320;
	ResolutionY = 240;
}

void UAeroThermalCameraComponent::ConfigureFrame(FImageWriteTask& Image) const
{
	Image.PixelPreProcessors.Add([Cold = ColdColor, Mid = MidColor, Hot = HotColor](FImagePixelData* PixelData)
	{
		auto& Pixels = static_cast<TImagePixelData<FColor>*>(PixelData)->Pixels;
		for (FColor& Pixel : Pixels)
		{
			const float Luma = (0.299f * Pixel.R + 0.587f * Pixel.G + 0.114f * Pixel.B) / 255.0f;
			const FLinearColor Color = Luma < 0.5f ? FMath::Lerp(Cold, Mid, Luma * 2.0f)
				: FMath::Lerp(Mid, Hot, (Luma - 0.5f) * 2.0f);
			Pixel = Color.ToFColor(true);
		}
	});
}

void UAeroThermalCameraComponent::AddSensorFields(TSharedRef<FJsonObject> Root, double SimulationSeconds) const
{
	// Ground truth: the atmosphere the airframe is actually flying through.
	float GroundTruthCelsius = -1000.0f;
	if (const UWorld* World = GetWorld())
	{
		if (const AAeroWeatherDirector* Weather = Cast<AAeroWeatherDirector>(
				UGameplayStatics::GetActorOfClass(World, AAeroWeatherDirector::StaticClass())))
		{
			GroundTruthCelsius = Weather->GetWeatherState().AirTemperatureC;
		}
	}

	// The shared deterministic draw keeps this channel's noise consistent with the others.
	const float Gaussian = AeroRecord::GaussianSample(SampleCount, SimulationSeconds, 5);
	const bool bDropped = AeroRecord::DeterministicFraction(SampleCount, SimulationSeconds, 95) < DropoutProbability;
	const float MeasuredCelsius = GroundTruthCelsius + SensorBiasCelsius + Gaussian * SensorNoiseSigmaCelsius;

	TSharedRef<FJsonObject> Thermal = MakeShared<FJsonObject>();
	Thermal->SetNumberField(TEXT("ambient_air_c_ground_truth"), GroundTruthCelsius);
	Thermal->SetBoolField(TEXT("dropout"), bDropped);
	if (!bDropped)
	{
		Thermal->SetNumberField(TEXT("ambient_air_c_measured"), MeasuredCelsius);
	}
	Thermal->SetNumberField(TEXT("sensor_bias_c"), SensorBiasCelsius);
	Thermal->SetNumberField(TEXT("sensor_sigma_c"), SensorNoiseSigmaCelsius);
	Thermal->SetNumberField(TEXT("dropout_probability"), DropoutProbability);
	Thermal->SetStringField(TEXT("image_kind"), TEXT("false_colour"));
	Root->SetObjectField(TEXT("thermal"), Thermal);
	SetLastMeasurement(Thermal);

	if (!bDropped)
	{
		LastMeasuredAmbientC = MeasuredCelsius;
	}
}
