// Copyright AeroSentinel. All Rights Reserved.

#include "Sensors/AeroSensorComponent.h"

#include "Core/AeroLog.h"
#include "Core/AeroSimClockSubsystem.h"
#include "EngineGlobals.h"
#include "Drone/AeroDronePawn.h"
#include "Drone/AeroFlightReport.h"
#include "Misc/App.h"

UAeroSensorComponent::UAeroSensorComponent()
{
	// Sensors are driven by the simulation clock, never by frame tick.
	PrimaryComponentTick.bCanEverTick = false;
}

void UAeroSensorComponent::BeginPlay()
{
	Super::BeginPlay();

	PendingSimSeconds = 0.0f;

	if (UWorld* World = GetWorld())
	{
		if (UAeroSimClockSubsystem* Clock = World->GetSubsystem<UAeroSimClockSubsystem>())
		{
			Clock->OnTimeAdvanced.AddDynamic(this, &UAeroSensorComponent::HandleSimTimeAdvanced);
			UE_LOG(LogAeroSentinel, Log, TEXT("Sensor %s bound to the sim clock, interval %.2f sim s"),
				*SensorName, CaptureIntervalSimSeconds);
			return;
		}
	}

	UE_LOG(LogAeroSentinel, Warning, TEXT("Sensor %s could not bind to the sim clock and will not sample"), *SensorName);
}

void UAeroSensorComponent::EndPlay(const EEndPlayReason::Type EndPlayReason)
{
	if (UWorld* World = GetWorld())
	{
		if (UAeroSimClockSubsystem* Clock = World->GetSubsystem<UAeroSimClockSubsystem>())
		{
			Clock->OnTimeAdvanced.RemoveDynamic(this, &UAeroSensorComponent::HandleSimTimeAdvanced);
		}
	}

	Super::EndPlay(EndPlayReason);
}

void UAeroSensorComponent::SetSensorEnabled(bool bEnabled)
{
	bSensorEnabled = bEnabled;
	PendingSimSeconds = 0.0f;
}

void UAeroSensorComponent::HandleSimTimeAdvanced(double SimulationSeconds, float DeltaSimSeconds)
{
	if (!bSensorEnabled || DeltaSimSeconds <= 0.0f)
	{
		return;
	}

	const double Interval = FMath::Max(CaptureIntervalSimSeconds, 0.01f);
	PendingSimSeconds += DeltaSimSeconds;

	if (PendingSimSeconds >= Interval)
	{
		const int32 Due = FMath::FloorToInt(PendingSimSeconds / Interval);
		PendingSimSeconds -= Due * Interval;
		const bool bCamera = SensorName == TEXT("RGB") || SensorName == TEXT("Thermal");
		const bool bCanCapture = !bCamera || (FApp::CanEverRender() && LastCaptureFrame != GFrameCounter);
		const int32 Skipped = Due - (bCanCapture ? 1 : 0);
		if (Skipped > 0)
		{
			SkippedCaptureCount += Skipped;
			if (bCamera)
			{
				const auto* Drone = Cast<AAeroDronePawn>(GetOwner());
				if (auto Report = Drone ? Drone->GetFlightReport() : nullptr)
				{
					Report->SkipCamera(SensorName, FApp::CanEverRender() ? TEXT("capture_cadence") : TEXT("no_renderer"), Skipped);
				}
			}
			if (SkippedCaptureCount == Skipped)
			{
				UE_LOG(LogAeroSentinel, Warning, TEXT("%s skipped %d due capture(s) at %.3f sim s. See SkippedCaptureCount."),
					*SensorName, Skipped, SimulationSeconds);
			}
		}
		if (bCanCapture)
		{
			LastCaptureFrame = GFrameCounter;
			CaptureSample(SimulationSeconds);
		}
	}
}

void UAeroSensorComponent::RegisterSample(double SimulationSeconds, TSharedPtr<const FJsonObject> Measurement)
{
	LastMeasurement = MoveTemp(Measurement);
	LastSampleSimSeconds = SimulationSeconds;
	++SampleCount;
	if (const auto* Drone = Cast<AAeroDronePawn>(GetOwner()))
	{
		if (auto Report = Drone->GetFlightReport()) Report->CountSample(SensorName);
	}
	OnSampleTaken.Broadcast(SampleCount, SimulationSeconds);
}
