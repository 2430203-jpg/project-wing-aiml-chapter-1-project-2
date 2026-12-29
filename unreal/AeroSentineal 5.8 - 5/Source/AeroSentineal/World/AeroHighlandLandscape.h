// Copyright AeroSentinel. All Rights Reserved.
#pragma once

#include "CoreMinimal.h"
#include "GameFramework/Actor.h"
#include "AeroHighlandLandscape.generated.h"

/** Surface water on two monitored slopes, and the ground lookup shared by the rest of the simulation. */
UCLASS(NotBlueprintable, Transient)
class AAeroHighlandLandscape : public AActor
{
	GENERATED_BODY()

public:
	AAeroHighlandLandscape();

	/** Find the ground at XY: a landscape, or a mesh whose component is tagged AeroTerrain. Ignores scenery, roofs and the airframe. */
	static bool TraceTerrain(UWorld& World, const FVector& Position, FHitResult& Hit);
	static AAeroHighlandLandscape* ForWorld(UWorld* World);
	void AdvanceSurfaceWater(double RainMmH, double Seconds);
	void ResetSurfaceWater();
	bool SampleSurfaceWater(const FVector& Site, bool& bGully, double& StoredMm, double& Wetness) const;
	void SoilCommand(const TArray<FString>& Args, FOutputDevice& Out);

protected:
	virtual void BeginPlay() override;

private:
	bool FindPlot(int32 Index, FHitResult& Centre) const;
	void FindPlots();
	double SlopeWaterMm = 0, GullyWaterMm = 0;
	double SaturatedSeconds = 0, NextSlideCheck = 0;
	bool bSlideEnabled = false, bSlideTriggered = false;
	struct FSoilPlot
	{
		FVector Centre = FVector::ZeroVector;
		FVector Uphill = FVector::ZeroVector;
	};
	FSoilPlot Plots[2];
	FTimerHandle PlotTimer;
};
