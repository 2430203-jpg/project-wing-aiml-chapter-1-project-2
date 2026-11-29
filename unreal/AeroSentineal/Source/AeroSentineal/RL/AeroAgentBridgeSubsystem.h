// Copyright AeroSentinel. All Rights Reserved.

#pragma once

#include "CoreMinimal.h"
#include "Subsystems/WorldSubsystem.h"
#include "AeroAgentBridgeSubsystem.generated.h"

class AAeroDronePawn;

/**
 * Step/reset control bridge between this simulation and an external training process.
 *
 * The airframe already exposes a reinforcement-learning API (external control, ApplyFlightCommand,
 * GetObservationVector, ResetEpisode, ComputeStepReward). What was missing was a transport: an
 * outside Python/Gym loop had no way to reach into the running simulation. This subsystem provides
 * that transport as two files under <Project>/Simulation/AgentBridge/:
 *
 *   action.json       written by the trainer, read here
 *   observation.json  written here, read by the trainer
 *
 * Protocol, one step:
 *   1. trainer writes action.json:  {"session": "<id>", "step": 1, "vx": 800, "vy": 0, "vz": 0, "yaw_rate": 15}
 *      or, at the start of an episode: {"session": "<new-id>", "step": 0, "reset": true}
 *   2. this subsystem notices the new file, applies the command, and writes observation.json:
 *      {"session": "<id>", "step": 1, "state": 8, "pos": [..], "vel": [..], "yaw": .., "obs": [..],
 *       "reward": .., "terminated": false, "truncated": false, "done": false}
 *   3. trainer waits for "session" and "step" in observation.json to match, then reads it.
 *
 * A step id is echoed so the trainer never consumes a stale observation, and an unparsable action
 * file (still being written) is simply skipped until the next tick instead of being applied as 0.
 *
 * Files rather than sockets on purpose: it needs only the Json module this project already uses for
 * dataset records, it survives an editor restart, and a training run can be inspected after the fact
 * by looking at the last action and observation on disk.
 */
UCLASS()
class AEROSENTINEAL_API UAeroAgentBridgeSubsystem : public UWorldSubsystem
{
	GENERATED_BODY()

public:
	virtual void Initialize(FSubsystemCollectionBase& Collection) override;
	virtual void Deinitialize() override;

	/** Start or stop polling the action file. Stopping also returns the airframe to its mission FSM. */
	UFUNCTION(BlueprintCallable, Category = "Aero|RL")
	void SetBridgeEnabled(bool bEnabled);

	UFUNCTION(BlueprintPure, Category = "Aero|RL")
	bool IsBridgeEnabled() const { return bBridgeEnabled; }

	/** Absolute path the trainer writes its action to. */
	UFUNCTION(BlueprintPure, Category = "Aero|RL")
	FString GetActionFilePath() const;

	/** Absolute path this subsystem writes the observation to. */
	UFUNCTION(BlueprintPure, Category = "Aero|RL")
	FString GetObservationFilePath() const;

	/** Steps processed since the last reset. */
	UFUNCTION(BlueprintPure, Category = "Aero|RL")
	int32 GetStepIndex() const { return StepIndex; }

protected:
	/** One poll: read a new action if there is one, apply it, publish the observation. */
	void PollBridge();

	AAeroDronePawn* ResolveDrone();

	void WriteObservation(int32 Step);

	FString SessionId;

	/** Poll the action file every frame by default; a 60 Hz trainer and a 60 Hz sim stay in step. */
	UPROPERTY(EditAnywhere, Category = "Aero|RL")
	bool bAutoStart = true;

	UPROPERTY(EditAnywhere, Category = "Aero|RL")
	float PollHz = 60.0f;

private:
	bool bBridgeEnabled = false;

	/** Tick count of the action file when it was last applied, so one write is applied exactly once. */
	int64 LastActionStamp = 0;

	int32 StepIndex = 0;

	TWeakObjectPtr<AAeroDronePawn> CachedDrone;

	FTimerHandle PollTimer;
};
