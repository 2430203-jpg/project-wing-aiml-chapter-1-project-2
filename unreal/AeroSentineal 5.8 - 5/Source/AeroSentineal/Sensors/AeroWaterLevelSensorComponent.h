// Copyright AeroSentinel. All Rights Reserved.

#pragma once

#include "CoreMinimal.h"
#include "Sensors/AeroSensorComponent.h"
#include "AeroWaterLevelSensorComponent.generated.h"

/**
 * Measures standing water depth at the sensor location from live flood ground truth.
 */
UCLASS(ClassGroup = (Aero), meta = (BlueprintSpawnableComponent))
class AEROSENTINEAL_API UAeroWaterLevelSensorComponent : public UAeroSensorComponent
{
	GENERATED_BODY()

public:
	UAeroWaterLevelSensorComponent();

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Aero|Sensor")
	float SensorBiasCm = 0.5f;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Aero|Sensor")
	float SensorNoiseSigmaCm = 1.5f;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Aero|Sensor", meta = (ClampMin = "0.0", ClampMax = "1.0"))
	float DropoutProbability = 0.02f;

	double OutageStartScenarioSeconds = -1;
	double OutageEndScenarioSeconds = -1;
	void ResetScenarioNoise(int32 Seed);

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Aero|Sensor")
	bool bWriteRecordsToDisk = true;

	/** Last non-dropped measured standing water, cm. Read by the flood detection condition. */
	UFUNCTION(BlueprintPure, Category = "Aero|Sensor")
	float GetLastMeasuredDepthCm() const { return LastMeasuredDepthCm; }

	bool HasMeasuredDepth() const { return bHasMeasuredDepth; }

protected:
	virtual void CaptureSample(double SimulationSeconds) override;

private:
	float LastMeasuredDepthCm = 0.0f;

	bool bHasMeasuredDepth = false;

	FRandomStream ScenarioNoise;
	bool bUseScenarioNoise = false;
};
