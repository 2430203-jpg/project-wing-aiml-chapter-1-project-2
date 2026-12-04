#include "Drone/AeroFlightReport.h"
#include "Core/AeroLog.h"
#include "Core/AeroSimClockSubsystem.h"
#include "Dom/JsonObject.h"
#include "Drone/AeroDronePawn.h"
#include "Engine/World.h"
#include "EngineUtils.h"
#include "HAL/IConsoleManager.h"
#include "Misc/Paths.h"
#include "Misc/ScopeLock.h"
#include "Sensors/AeroRecordWriter.h"

namespace
{
	double SimTime(UWorld& World)
	{
		const auto* Clock = World.GetSubsystem<UAeroSimClockSubsystem>();
		return Clock ? Clock->GetSimulationSeconds() : 0;
	}

	FAutoConsoleCommand ReportCommand(TEXT("aero.FlightReport"), TEXT("Write a performance snapshot of each active flight."),
		FConsoleCommandWithWorldArgsAndOutputDeviceDelegate::CreateLambda([](const TArray<FString>&, UWorld* World, FOutputDevice& Out)
		{
			if (!World) return;
			bool bFound = false;
			for (TActorIterator<AAeroDronePawn> It(World); It; ++It)
			{
				if (auto Report = It->GetFlightReport())
				{
					Report->PrintSnapshot(Out);
					bFound = true;
				}
			}
			if (!bFound) Out.Log(TEXT("No airborne flight. Completed reports are in Saved/FlightReports."));
		}));
}

TSharedRef<FAeroFlightReport> FAeroFlightReport::Start(UWorld& World, const FString& DroneName)
{
	auto Report = MakeShared<FAeroFlightReport>();
	Report->FlightWorld = &World;
	Report->Drone = DroneName;
	Report->StartedUtc = FDateTime::UtcNow().ToIso8601();
	Report->FlightId = FGuid::NewGuid().ToString(EGuidFormats::Digits);
	Report->Directory = FPaths::ConvertRelativePathToFull(FPaths::ProjectSavedDir() / TEXT("FlightReports"));
	Report->StartSim = SimTime(World);
	Report->Cameras.Add(TEXT("RGB"));
	Report->Cameras.Add(TEXT("Thermal"));
	Report->FrameHandle = FWorldDelegates::OnWorldPostActorTick.AddSP(Report, &FAeroFlightReport::Frame);
	return Report;
}

void FAeroFlightReport::Frame(UWorld* World, ELevelTick TickType, float)
{
	if (World != FlightWorld || TickType == LEVELTICK_ViewportsOnly || World->IsPaused())
	{
		if (World == FlightWorld) LastFrame = 0;
		return;
	}
	const double Now = FPlatformTime::Seconds();
	if (LastFrame > 0) FrameMs.Add(static_cast<float>((Now - LastFrame) * 1000));
	LastFrame = Now;
}

void FAeroFlightReport::CountSample(const FString& Sensor)
{
	++Samples.FindOrAdd(Sensor); // Flight samples and frame times have a single game-thread writer.
}

void FAeroFlightReport::SkipCamera(const FString& Sensor, const TCHAR* Reason, int32 Count)
{
	FScopeLock Lock(&Mutex);
	auto& Camera = Cameras.FindOrAdd(Sensor);
	Camera.Requested += Count;
	Camera.Skipped.FindOrAdd(Reason) += Count;
}

void FAeroFlightReport::QueueCamera(const FString& Sensor)
{
	FScopeLock Lock(&Mutex);
	auto& Camera = Cameras.FindOrAdd(Sensor);
	++Camera.Requested;
	++Camera.Pending;
}

void FAeroFlightReport::CompleteCamera(const FString& Sensor, bool bSaved)
{
	FScopeLock Lock(&Mutex);
	auto& Camera = Cameras.FindChecked(Sensor);
	--Camera.Pending;
	if (bSaved) ++Camera.Saved;
	else ++Camera.Failed;
	if (!EndReason.IsEmpty())
	{
		for (const auto& Entry : Cameras) if (Entry.Value.Pending) return;
		WriteLocked();
	}
}

void FAeroFlightReport::PrintSnapshot(FOutputDevice& Out)
{
	FScopeLock Lock(&Mutex);
	EndSim = SimTime(*FlightWorld);
	Out.Logf(TEXT("Flight report: %s"), *WriteLocked(&Out));
}

void FAeroFlightReport::Finish(const TCHAR* Reason)
{
	FWorldDelegates::OnWorldPostActorTick.Remove(FrameHandle);
	FScopeLock Lock(&Mutex);
	EndReason = Reason;
	EndSim = SimTime(*FlightWorld);
	FlightWorld = nullptr;
	UE_LOG(LogAeroSentinel, Log, TEXT("Flight report (%s): %s"), Reason, *WriteLocked());
}

FString FAeroFlightReport::WriteLocked(FOutputDevice* Out)
{
	auto Root = MakeShared<FJsonObject>();
	Root->SetStringField(TEXT("flight_id"), FlightId);
	Root->SetStringField(TEXT("drone"), Drone);
	Root->SetStringField(TEXT("started_utc"), StartedUtc);
	Root->SetNumberField(TEXT("start_sim_s"), StartSim);
	Root->SetNumberField(TEXT("end_sim_s"), EndSim);
	Root->SetStringField(TEXT("end_reason"), EndReason);
	Root->SetNumberField(TEXT("frame_intervals"), FrameMs.Num());
	if (!FrameMs.IsEmpty())
	{
		auto Sorted = FrameMs;
		Sorted.Sort();
		double Total = 0;
		for (float Ms : Sorted) Total += Ms;
		const double Mean = Total / Sorted.Num();
		const float P95 = Sorted[FMath::CeilToInt(0.95 * Sorted.Num()) - 1];
		Root->SetNumberField(TEXT("mean_frame_ms"), Mean);
		Root->SetNumberField(TEXT("p95_frame_ms"), P95);
		Root->SetNumberField(TEXT("max_frame_ms"), Sorted.Last());
		if (Out) Out->Logf(TEXT("Flight at %.1f sim s: %d intervals, mean %.1f ms, p95 %.1f ms"), EndSim, Sorted.Num(), Mean, P95);
	}
	auto CameraRows = MakeShared<FJsonObject>();
	int32 Pending = 0;
	for (const auto& Entry : Cameras)
	{
		const auto& Counts = Entry.Value;
		auto Row = MakeShared<FJsonObject>();
		Row->SetNumberField(TEXT("requested"), Counts.Requested);
		Row->SetNumberField(TEXT("png_saved"), Counts.Saved);
		Row->SetNumberField(TEXT("failed"), Counts.Failed);
		Row->SetNumberField(TEXT("pending"), Counts.Pending);
		auto Skipped = MakeShared<FJsonObject>();
		for (const auto& Skip : Counts.Skipped) Skipped->SetNumberField(Skip.Key, Skip.Value);
		if (Out)
		{
			Out->Logf(TEXT("%s: %d due, %d PNGs saved, %d pending, %d failed"),
				*Entry.Key, Counts.Requested, Counts.Saved, Counts.Pending, Counts.Failed);
			for (const auto& Skip : Counts.Skipped) Out->Logf(TEXT("  %s: %d skipped"), *Skip.Key, Skip.Value);
		}
		Row->SetObjectField(TEXT("skipped"), Skipped);
		CameraRows->SetObjectField(Entry.Key, Row);
		Pending += Counts.Pending;
	}
	Root->SetObjectField(TEXT("cameras"), CameraRows);
	auto SensorRows = MakeShared<FJsonObject>();
	for (const auto& Entry : Samples) SensorRows->SetNumberField(Entry.Key, Entry.Value);
	Root->SetObjectField(TEXT("sensor_samples"), SensorRows);
	Root->SetStringField(TEXT("status"), EndReason.IsEmpty() ? TEXT("active") : Pending ? TEXT("draining") : TEXT("complete"));
	return AeroRecord::SaveRecord(Root, Directory, FlightId);
}
