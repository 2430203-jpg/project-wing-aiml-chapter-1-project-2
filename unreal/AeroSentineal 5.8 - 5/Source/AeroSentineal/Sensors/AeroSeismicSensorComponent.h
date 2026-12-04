// Copyright AeroSentinel. All Rights Reserved.

#pragma once

#include "CoreMinimal.h"
#include "Sensors/AeroSensorComponent.h"
#include "AeroSeismicSensorComponent.generated.h"

/**
 * Seismic channel: normalised ground-shaking intensity at the sensor's position.
 *
 * Ground truth is the live earthquake instances' shaking field, so the channel reads the same truth
 * the rupture is rendered from. Reported as truth plus a measurement carrying bias, gaussian noise and
 * dropout, matching every other sensor on the airframe - an instrument that never failed would make the
 * detection layer look better than the data it trains on.
 */
UCLASS(ClassGroup = (Aero), meta = (BlueprintSpawnableComponent))
class AEROSENTINEAL_API UAeroSeismicSensorComponent : public UAeroSensorComponent
{
	GENERATED_BODY()

public:
	UAeroSeismicSensorComponent();

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Aero|Sensor")
	float SensorBiasIntensity = 0.01f;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Aero|Sensor")
	float SensorNoiseSigmaIntensity = 0.02f;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Aero|Sensor", meta = (ClampMin = "0.0", ClampMax = "1.0"))
	float DropoutProbability = 0.02f;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Aero|Sensor")
	bool bWriteRecordsToDisk = true;

	/** Last non-dropped measured intensity, 0..1. */
	UFUNCTION(BlueprintPure, Category = "Aero|Sensor")
	float GetLastMeasuredIntensity() const { return LastMeasuredIntensity; }

	bool HasMeasuredIntensity() const { return bHasMeasuredIntensity; }

	void ResetMeasuredIntensity()
	{
		LastMeasuredIntensity = 0.0f;
		bHasMeasuredIntensity = false;
	}

protected:
	virtual void CaptureSample(double SimulationSeconds) override;

private:
	float LastMeasuredIntensity = 0.0f;

	bool bHasMeasuredIntensity = false;
};
