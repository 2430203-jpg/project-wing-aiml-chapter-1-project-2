// Copyright AeroSentinel. All Rights Reserved.
#pragma once

#include "CoreMinimal.h"
#include "GameFramework/Actor.h"
#include "AeroHighlandLandscape.generated.h"

class UInstancedStaticMeshComponent;
class UProceduralMeshComponent;
class UDecalComponent;
class UMaterialInstanceDynamic;

/** Darjeeling-inspired ridge skyline and planted slopes around the AeroValley flight area. */
UCLASS(NotBlueprintable, Transient)
class AAeroHighlandLandscape : public AActor
{
	GENERATED_BODY()

public:
	AAeroHighlandLandscape();

	/** Find loaded landscape collision at XY, ignoring scenery, roofs and the airframe. */
	static bool TraceTerrain(UWorld& World, const FVector& Position, FHitResult& Hit);
	static AAeroHighlandLandscape* ForWorld(UWorld* World);
	void AdvanceSurfaceWater(double RainMmH, double Seconds);
	void ResetSurfaceWater();
	bool SampleSurfaceWater(const FVector& Site, bool& bGully, double& StoredMm, double& Wetness) const;
	void SoilCommand(const TArray<FString>& Args, FOutputDevice& Out);

protected:
	virtual void BeginPlay() override;

private:
	void BuildRidges();
	void PlantRows();
	bool FindPlot(int32 Index, FHitResult& Centre) const;
	void UpdateWetGround();
	double SlopeWaterMm = 0, GullyWaterMm = 0;
	double VisualElapsed = 0, SaturatedSeconds = 0, NextSlideCheck = 0;
	bool bSlideEnabled = false, bSlideTriggered = false;
	UPROPERTY()
	TObjectPtr<UDecalComponent> WetGround[2];
	UPROPERTY()
	TObjectPtr<UMaterialInstanceDynamic> WetMaterial[2];

	UPROPERTY()
	TObjectPtr<UProceduralMeshComponent> Ridges;
	UPROPERTY()
	TObjectPtr<UInstancedStaticMeshComponent> Tea;
	UPROPERTY()
	TObjectPtr<UInstancedStaticMeshComponent> StreamRocks;

	struct FTeaPlot
	{
		FVector Centre = FVector::ZeroVector;
		FVector Uphill = FVector::ZeroVector;
		int32 NextRow = 0;
	};
	FTeaPlot Plots[2];
	FTimerHandle PlantTimer;
};
