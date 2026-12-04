// Copyright AeroSentinel. All Rights Reserved.

#pragma once

#include "CoreMinimal.h"
#include "Subsystems/WorldSubsystem.h"
#include "Core/AeroTypes.h"
#include "AeroHazardDetectionSubsystem.generated.h"

class AAeroDronePawn;

/**
 * One hazard the sensor suite has decided is happening.
 *
 * This is the detector's conclusion, not the world's ground truth: it can be wrong, it can be late, and
 * it only exists when the thresholds below were met on MEASURED values. Keeping that separate from
 * FAeroGroundTruth is the whole point - a dataset that used truth as a detection is a dataset with no
 * detection problem in it.
 */
USTRUCT(BlueprintType)
struct AEROSENTINEAL_API FAeroHazardDetection
{
	GENERATED_BODY()

	UPROPERTY(BlueprintReadOnly, Category = "Aero|Detection")
	EAeroDisasterType DisasterType = EAeroDisasterType::None;

	/** How far past the threshold the last reading was, 0..1. Not a probability. */
	UPROPERTY(BlueprintReadOnly, Category = "Aero|Detection")
	float Confidence = 0.0f;

	/** Where the measurement that triggered it was taken. */
	UPROPERTY(BlueprintReadOnly, Category = "Aero|Detection")
	FVector WorldLocation = FVector::ZeroVector;

	UPROPERTY(BlueprintReadOnly, Category = "Aero|Detection")
	double SimulationSeconds = 0.0;

	/** Which channels crossed their threshold, for the log and the HUD. */
	UPROPERTY(BlueprintReadOnly, Category = "Aero|Detection")
	FString Evidence;
};

DECLARE_DYNAMIC_MULTICAST_DELEGATE_OneParam(FAeroHazardDetectedSignature, const FAeroHazardDetection&, Detection);

/**
 * Sensor-confirmed hazard detection: the condition layer that was missing.
 *
 * Nothing in the simulation previously decided that a hazard was happening. The patrol layer could be
 * told to investigate, but the only caller was a console command, so nothing was ever detected - the
 * drone had no reason to fly anywhere. This subsystem is that decision.
 *
 * Each family has its own condition, and every condition reads a MEASURED channel, never ground truth:
 *
 *   Flood       standing water depth from the water-level channel
 *   ForestFire  PM2.5 from the gas channel, or air temperature from the weather channel
 *   Landslide   soil moisture AND rainfall, both above threshold - the wet-slope precursor
 *   Earthquake  seismic intensity from the seismic channel
 *
 * A condition has to hold for TriggerSustainSimSeconds before it counts, so a single noisy sample does
 * not raise an alarm, and a family that stays true does not re-raise once per tick: after a detection the
 * family is quiet for DetectionCooldownSimSeconds.
 *
 * A detection submits an FAeroAnomalyRequest to UAeroPatrolSubsystem, which is what actually sends the
 * airframe to look, and broadcasts OnHazardDetected so a HUD or an external agent can observe it.
 */
UCLASS()
class AEROSENTINEAL_API UAeroHazardDetectionSubsystem : public UTickableWorldSubsystem
{
	GENERATED_BODY()

public:
	//~ Begin UWorldSubsystem
	virtual bool DoesSupportWorldType(const EWorldType::Type WorldType) const override;
	virtual void OnWorldBeginPlay(UWorld& InWorld) override;
	//~ End UWorldSubsystem

	//~ Begin FTickableGameObject
	virtual void Tick(float DeltaSeconds) override;
	virtual TStatId GetStatId() const override;
	//~ End FTickableGameObject

	/** Runs the conditions once over the accumulated sim-time. Public so a test can force an evaluation. */
	UFUNCTION(BlueprintCallable, Category = "Aero|Detection")
	void EvaluateDetections();

	UFUNCTION(BlueprintCallable, Category = "Aero|Detection")
	void SetDetectionEnabled(EAeroDisasterType Type, bool bEnabled);

	UFUNCTION(BlueprintPure, Category = "Aero|Detection")
	bool IsDetectionEnabled(EAeroDisasterType Type) const;

	/** Everything detected this episode, oldest first. */
	UFUNCTION(BlueprintCallable, Category = "Aero|Detection")
	void GetDetections(TArray<FAeroHazardDetection>& OutDetections) const;

	UFUNCTION(BlueprintPure, Category = "Aero|Detection")
	int32 GetDetectionCount() const { return Detections.Num(); }

	UFUNCTION(BlueprintCallable, Category = "Aero|Detection")
	void ClearDetections();

	UPROPERTY(BlueprintAssignable, Category = "Aero|Detection")
	FAeroHazardDetectedSignature OnHazardDetected;

	/** Optional level override; otherwise the first AAeroDronePawn is used. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Aero|Detection")
	TObjectPtr<AAeroDronePawn> Drone;

	// ---------------------------------------------------------------- thresholds

	/** Measured standing water that counts as flooding, cm. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Aero|Detection|Flood")
	float FloodDepthThresholdCm = 25.0f;

	/** Measured PM2.5 that counts as a fire's smoke, ug/m3 against a ~8 ug/m3 background. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Aero|Detection|Fire")
	float FirePm25ThresholdUgPerM3 = 120.0f;

	/** Measured air temperature that counts as fire heat, Celsius against a ~22 C ambient. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Aero|Detection|Fire")
	float FireTemperatureThresholdC = 70.0f;

	/** Measured soil moisture fraction that marks a slope as primed to fail. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Aero|Detection|Landslide")
	float LandslideMoistureThreshold = 0.62f;

	/** Measured rainfall that has to accompany it, mm/h. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Aero|Detection|Landslide")
	float LandslideRainfallThresholdMmPerHour = 3.0f;

	/** Measured seismic intensity that counts as an earthquake, 0..1. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Aero|Detection|Earthquake")
	float EarthquakeSeismicThreshold = 0.25f;

	/** How long a condition must hold before it is believed, simulation seconds. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Aero|Detection")
	float TriggerSustainSimSeconds = 5.0f;

	/** How long a family stays quiet after it was detected, simulation seconds. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Aero|Detection")
	float DetectionCooldownSimSeconds = 90.0f;

	/** Submit the investigation request to the patrol layer when a hazard is detected. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Aero|Detection")
	bool bDispatchPatrol = true;

protected:
	/** Applies one family's condition for this evaluation step. */
	void ApplyCondition(EAeroDisasterType Type, bool bConditionMet, float Confidence, const FString& Evidence);

	AAeroDronePawn* ResolveDrone() const;

	void RegisterDetection(EAeroDisasterType Type, float Confidence, const FString& Evidence);

	/** Sim seconds the current run of each family's condition has lasted. */
	UPROPERTY(Transient)
	TMap<EAeroDisasterType, float> ConditionSeconds;

	/** Sim instant each family was last detected, for the cooldown. */
	UPROPERTY(Transient)
	TMap<EAeroDisasterType, double> LastDetectedSeconds;

	UPROPERTY(Transient)
	TArray<FAeroHazardDetection> Detections;

	/** Sim seconds the current Tick represents, so sustain is measured in simulation time. */
	float EvaluationDeltaSimSeconds = 0.0f;

	double LastEvaluationSimSeconds = 0.0;

	bool bFloodEnabled = true;
	bool bFireEnabled = true;
	bool bLandslideEnabled = true;
	bool bEarthquakeEnabled = true;
};
