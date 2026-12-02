// Copyright AeroSentinel. All Rights Reserved.
#pragma once

#include "CoreMinimal.h"
#include "GameFramework/Actor.h"
#include "AeroHighlandLandscape.generated.h"

class UInstancedStaticMeshComponent;
class UProceduralMeshComponent;

/** Darjeeling-inspired ridge skyline and planted slopes around the AeroValley flight area. */
UCLASS(NotBlueprintable, Transient)
class AAeroHighlandLandscape : public AActor
{
	GENERATED_BODY()

public:
	AAeroHighlandLandscape();

	/** Find loaded landscape collision at XY, ignoring scenery, roofs and the airframe. */
	static bool TraceTerrain(UWorld& World, const FVector& Position, FHitResult& Hit);

protected:
	virtual void BeginPlay() override;

private:
	void BuildRidges();
	void PlantRows();
	bool FindPlot(int32 Index, FHitResult& Centre) const;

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
