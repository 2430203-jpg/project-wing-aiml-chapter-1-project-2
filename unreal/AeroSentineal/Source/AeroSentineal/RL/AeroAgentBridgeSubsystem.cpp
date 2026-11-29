// Copyright AeroSentinel. All Rights Reserved.

#include "RL/AeroAgentBridgeSubsystem.h"

#include "Core/AeroLog.h"
#include "Core/AeroSimClockSubsystem.h"
#include "Drone/AeroDronePawn.h"
#include "Dom/JsonObject.h"
#include "Engine/World.h"
#include "HAL/PlatformFileManager.h"
#include "Kismet/GameplayStatics.h"
#include "Misc/FileHelper.h"
#include "Misc/Paths.h"
#include "Serialization/JsonReader.h"
#include "Serialization/JsonSerializer.h"
#include "Serialization/JsonWriter.h"
#include "TimerManager.h"

namespace
{
	const TCHAR* BridgeDirectory = TEXT("Simulation/AgentBridge");
	const TCHAR* ActionFileName = TEXT("action.json");
	const TCHAR* ObservationFileName = TEXT("observation.json");

	/** Created 2026-11-28. */
	FString BridgeDir()
	{
		return FPaths::Combine(FPaths::ProjectDir(), BridgeDirectory);
	}
}

void UAeroAgentBridgeSubsystem::Initialize(FSubsystemCollectionBase& Collection)
{
	Super::Initialize(Collection);

	// Editor-preview and commandlet worlds have no airframe to drive, so the bridge stays off there.
	const UWorld* World = GetWorld();
	const bool bPlayableWorld =
		World != nullptr &&
		(World->WorldType == EWorldType::Game || World->WorldType == EWorldType::PIE);

	if (bAutoStart && bPlayableWorld)
	{
		SetBridgeEnabled(true);
	}
}

void UAeroAgentBridgeSubsystem::Deinitialize()
{
	if (UWorld* World = GetWorld())
	{
		World->GetTimerManager().ClearTimer(PollTimer);
	}

	if (AAeroDronePawn* Drone = CachedDrone.Get())
	{
		Drone->ClearFlightCommand();
		Drone->SetExternalControlActive(false);
	}

	Super::Deinitialize();
}

void UAeroAgentBridgeSubsystem::SetBridgeEnabled(bool bEnabled)
{
	UWorld* World = GetWorld();
	if (!World)
	{
		return;
	}

	if (bBridgeEnabled == bEnabled)
	{
		return;
	}

	bBridgeEnabled = bEnabled;

	if (bEnabled)
	{
		if (!FMath::IsFinite(ActionDurationSeconds) ||
			ActionDurationSeconds < 0.02f ||
			ActionDurationSeconds > 5.0f)
		{
			UE_LOG(LogAeroSentinel, Warning,
				TEXT("Agent bridge action duration %.3f s is outside 0.02-5.0 s; it will be clamped."),
				ActionDurationSeconds);
		}
		IFileManager::Get().MakeDirectory(*BridgeDir(), true);

		// A stale action from a previous session must not fire as the first step of this one.
		LastActionStamp = 0;
		StepIndex = 0;
		SessionId.Reset();
		bStepPending = false;

		const float Interval = 1.0f / FMath::Max(PollHz, 1.0f);
		World->GetTimerManager().SetTimer(PollTimer, this, &UAeroAgentBridgeSubsystem::PollBridge, Interval, true);

		UE_LOG(LogAeroSentinel, Log, TEXT("Agent bridge enabled: action=%s observation=%s at %.0f Hz"),
			*GetActionFilePath(), *GetObservationFilePath(), PollHz);
	}
	else
	{
		World->GetTimerManager().ClearTimer(PollTimer);
		bStepPending = false;

		// Hand the airframe back to its own mission rather than leaving it frozen under a dead policy.
		if (AAeroDronePawn* Drone = CachedDrone.Get())
		{
			Drone->ClearFlightCommand();
			Drone->SetExternalControlActive(false);
		}

		UE_LOG(LogAeroSentinel, Log, TEXT("Agent bridge disabled after %d step(s)."), StepIndex);
	}
}

FString UAeroAgentBridgeSubsystem::GetActionFilePath() const
{
	return FPaths::Combine(BridgeDir(), ActionFileName);
}

FString UAeroAgentBridgeSubsystem::GetObservationFilePath() const
{
	return FPaths::Combine(BridgeDir(), ObservationFileName);
}

float UAeroAgentBridgeSubsystem::GetStepDurationSeconds(const AAeroDronePawn* Drone) const
{
	const float Duration = FMath::IsFinite(ActionDurationSeconds) ? ActionDurationSeconds : 0.1f;
	const float LeaseSeconds = Drone ? FMath::Max(Drone->ExternalControlLeaseSeconds, 0.1f) : 2.0f;
	const float LeaseSafeDuration = FMath::Max(LeaseSeconds - 0.05f, 0.02f);
	return FMath::Min(FMath::Clamp(Duration, 0.02f, 5.0f), LeaseSafeDuration);
}

AAeroDronePawn* UAeroAgentBridgeSubsystem::ResolveDrone()
{
	if (AAeroDronePawn* Cached = CachedDrone.Get())
	{
		return Cached;
	}

	UWorld* World = GetWorld();
	if (!World)
	{
		return nullptr;
	}

	AAeroDronePawn* Drone = Cast<AAeroDronePawn>(
		UGameplayStatics::GetActorOfClass(World, AAeroDronePawn::StaticClass()));
	CachedDrone = Drone;
	return Drone;
}

void UAeroAgentBridgeSubsystem::PollBridge()
{
	if (!bBridgeEnabled)
	{
		return;
	}

	if (bStepPending)
	{
		UWorld* World = GetWorld();
		UAeroSimClockSubsystem* Clock = World ? World->GetSubsystem<UAeroSimClockSubsystem>() : nullptr;
		if (!Clock)
		{
			bStepPending = false;
			if (AAeroDronePawn* Drone = CachedDrone.Get())
			{
				Drone->ClearFlightCommand();
				Drone->SetExternalControlActive(false);
			}
			UE_LOG(LogAeroSentinel, Error, TEXT("Agent bridge lost the simulation clock during a step."));
			return;
		}
		if (Clock->GetSimulationSeconds() - StepStartSimulationSeconds >= GetStepDurationSeconds(CachedDrone.Get()))
		{
			CompletePendingStep();
		}
		return;
	}

	const FString ActionPath = GetActionFilePath();

	// The file writes atomically enough for our purposes, but a half-written file must never be read
	// as "all zeroes": the parse failure below is the guard, and the timestamp is only advanced once a
	// command has actually been applied.
	if (!IFileManager::Get().FileExists(*ActionPath))
	{
		return;
	}

	const FDateTime Stamp = IFileManager::Get().GetTimeStamp(*ActionPath);
	const int64 StampTicks = Stamp.GetTicks();
	if (StampTicks == LastActionStamp)
	{
		return;
	}

	FString RawJson;
	if (!FFileHelper::LoadFileToString(RawJson, *ActionPath))
	{
		return;
	}

	TSharedPtr<FJsonObject> Action;
	const TSharedRef<TJsonReader<>> Reader = TJsonReaderFactory<>::Create(RawJson);
	if (!FJsonSerializer::Deserialize(Reader, Action) || !Action.IsValid())
	{
		// Still being written. Leave LastActionStamp alone so the finished file is picked up next tick.
		return;
	}

	AAeroDronePawn* Drone = ResolveDrone();
	if (!Drone)
	{
		return;
	}

	FString RequestedSession;
	if (!Action->TryGetStringField(TEXT("session"), RequestedSession) || RequestedSession.IsEmpty())
	{
		return;
	}
	int32 RequestedStep = StepIndex;
	if (!Action->TryGetNumberField(TEXT("step"), RequestedStep) || RequestedStep < 0)
	{
		return;
	}
	bool bReset = false;
	Action->TryGetBoolField(TEXT("reset"), bReset);

	if (bReset)
	{
		if (RequestedStep != 0)
		{
			return;
		}
	}
	else if (RequestedSession != SessionId || RequestedStep != StepIndex + 1)
	{
		return;
	}

	double Vx = 0.0;
	double Vy = 0.0;
	double Vz = 0.0;
	double YawRate = 0.0;
	if (!bReset)
	{
		if (!Action->TryGetNumberField(TEXT("vx"), Vx) ||
			!Action->TryGetNumberField(TEXT("vy"), Vy) ||
			!Action->TryGetNumberField(TEXT("vz"), Vz) ||
			!Action->TryGetNumberField(TEXT("yaw_rate"), YawRate) ||
			!FMath::IsFinite(Vx) || !FMath::IsFinite(Vy) ||
			!FMath::IsFinite(Vz) || !FMath::IsFinite(YawRate))
		{
			return;
		}
	}

	if (bReset)
	{
		int32 ScenarioSeed = INDEX_NONE;
		double RawScenarioSeed = 0.0;
		if (Action->TryGetNumberField(TEXT("scenario_seed"), RawScenarioSeed))
		{
			if (!FMath::IsFinite(RawScenarioSeed) ||
				RawScenarioSeed < 0.0 ||
				RawScenarioSeed > static_cast<double>(MAX_int32) ||
				static_cast<double>(static_cast<int32>(RawScenarioSeed)) != RawScenarioSeed)
			{
				UE_LOG(LogAeroSentinel, Warning, TEXT("Agent bridge rejected an invalid scenario_seed."));
				return;
			}
			ScenarioSeed = static_cast<int32>(RawScenarioSeed);
		}

		Drone->ResetEpisodeWithScenarioSeed(ScenarioSeed);
		Drone->SetExternalControlActive(true);
		Drone->ClearFlightCommand();

		UE_LOG(LogAeroSentinel, Log,
			TEXT("Agent bridge: episode reset at step %d with scenario seed %d."),
			RequestedStep, ScenarioSeed);
		StepIndex = RequestedStep;
		SessionId = RequestedSession;
		LastActionStamp = StampTicks;
		WriteObservation(StepIndex);
	}
	else
	{
		Drone->SetExternalControlActive(true);
		Drone->ApplyFlightCommand(
			FVector(static_cast<float>(Vx), static_cast<float>(Vy), static_cast<float>(Vz)),
			static_cast<float>(YawRate));

		UWorld* World = GetWorld();
		UAeroSimClockSubsystem* Clock = World ? World->GetSubsystem<UAeroSimClockSubsystem>() : nullptr;
		if (!Clock)
		{
			UE_LOG(LogAeroSentinel, Error, TEXT("Agent bridge could not start a step without the simulation clock."));
			Drone->ClearFlightCommand();
			Drone->SetExternalControlActive(false);
			return;
		}
		StepIndex = RequestedStep;
		SessionId = RequestedSession;
		LastActionStamp = StampTicks;
		PendingStep = RequestedStep;
		StepStartSimulationSeconds = Clock->GetSimulationSeconds();
		bStepPending = true;
	}
}

void UAeroAgentBridgeSubsystem::CompletePendingStep()
{
	AAeroDronePawn* Drone = CachedDrone.Get();
	if (!Drone)
	{
		bStepPending = false;
		UE_LOG(LogAeroSentinel, Error, TEXT("Agent bridge lost its drone during a pending step."));
		return;
	}

	Drone->ComputeStepReward();
	if (Drone->IsEpisodeTerminated() || Drone->IsEpisodeTruncated())
	{
		Drone->ClearFlightCommand();
	}
	bStepPending = false;
	WriteObservation(PendingStep);
}

void UAeroAgentBridgeSubsystem::WriteObservation(int32 Step)
{
	AAeroDronePawn* Drone = CachedDrone.Get();
	if (!Drone)
	{
		return;
	}

	TSharedRef<FJsonObject> Root = MakeShared<FJsonObject>();
	Root->SetStringField(TEXT("session"), SessionId);
	Root->SetNumberField(TEXT("step"), Step);
	Root->SetNumberField(TEXT("episode_seconds"), Drone->GetEpisodeSimSeconds());
	Root->SetNumberField(TEXT("goal_radius_cm"), Drone->GetEpisodeGoalRadiusCm());
	Root->SetNumberField(TEXT("state"), static_cast<int32>(Drone->GetDroneState()));

	const FVector Location = Drone->GetActorLocation();
	const FVector Home = Drone->GetHomeLocation();
	const FVector Velocity = Drone->CurrentVelocity;

	TArray<TSharedPtr<FJsonValue>> Position;
	Position.Add(MakeShared<FJsonValueNumber>(Location.X));
	Position.Add(MakeShared<FJsonValueNumber>(Location.Y));
	Position.Add(MakeShared<FJsonValueNumber>(Location.Z));
	Root->SetArrayField(TEXT("pos"), Position);

	TArray<TSharedPtr<FJsonValue>> HomeArray;
	HomeArray.Add(MakeShared<FJsonValueNumber>(Home.X));
	HomeArray.Add(MakeShared<FJsonValueNumber>(Home.Y));
	HomeArray.Add(MakeShared<FJsonValueNumber>(Home.Z));
	Root->SetArrayField(TEXT("home"), HomeArray);

	TArray<TSharedPtr<FJsonValue>> VelocityArray;
	VelocityArray.Add(MakeShared<FJsonValueNumber>(Velocity.X));
	VelocityArray.Add(MakeShared<FJsonValueNumber>(Velocity.Y));
	VelocityArray.Add(MakeShared<FJsonValueNumber>(Velocity.Z));
	Root->SetArrayField(TEXT("vel"), VelocityArray);

	Root->SetNumberField(TEXT("yaw"), Drone->GetActorRotation().Yaw);

	TArray<TSharedPtr<FJsonValue>> Observation;
	for (const float Value : Drone->GetObservationVector())
	{
		Observation.Add(MakeShared<FJsonValueNumber>(Value));
	}
	Root->SetArrayField(TEXT("obs"), Observation);

	Root->SetNumberField(TEXT("reward"), Drone->GetLastStepReward());
	Root->SetNumberField(TEXT("step_duration_seconds"), GetStepDurationSeconds(Drone));
	Root->SetBoolField(TEXT("terminated"), Drone->IsEpisodeTerminated());
	Root->SetBoolField(TEXT("truncated"), Drone->IsEpisodeTruncated());
	Root->SetBoolField(TEXT("done"),
		Drone->IsEpisodeTerminated() || Drone->IsEpisodeTruncated());

	FString Serialized;
	const TSharedRef<TJsonWriter<>> Writer = TJsonWriterFactory<>::Create(&Serialized);
	FJsonSerializer::Serialize(Root, Writer);

	FFileHelper::SaveStringToFile(Serialized, *GetObservationFilePath());
}
