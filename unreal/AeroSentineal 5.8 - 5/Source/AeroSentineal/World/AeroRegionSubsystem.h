// Copyright AeroSentinel. All Rights Reserved.

#pragma once

#include "CoreMinimal.h"
#include "Subsystems/WorldSubsystem.h"
#include "Core/AeroTypes.h"
#include "AeroRegionSubsystem.generated.h"

class AAeroZoneVolume;

/**
 * Answers "which region is this world location in?" for the whole simulation.
 *
 * The zone set is small (five volumes), so the actor list is walked on each query rather than
 * cached: there is no invalidation bug to have, and it returns the same answer in the editor as
 * during play, which is what makes zone placement verifiable without pressing Play.
 */
UCLASS()
class AEROSENTINEAL_API UAeroRegionSubsystem : public UWorldSubsystem
{
	GENERATED_BODY()

public:
	//~ Begin UWorldSubsystem
	virtual bool DoesSupportWorldType(const EWorldType::Type WorldType) const override;
	//~ End UWorldSubsystem

	/**
	 * Nearest zone to a point, whether or not the point is inside it. OutDistanceCm is the distance to
	 * that zone's bounds (0 when the point is inside). Returns false when the level has no zones at all.
	 *
	 * This exists because the five zone boxes are semantic regions, not a tiling of the landscape: a
	 * point in the gap between the forest and the river belongs to neither, yet a record taken there
	 * still has to be locatable by area. TryGetZoneAtLocation answers "is this point inside a zone",
	 * which is a different and equally necessary question - a consumer needs both, so neither answer
	 * is derived from the other.
	 */
	UFUNCTION(BlueprintCallable, Category = "AeroSentinel|Region")
	bool ResolveNearestZone(const FVector& WorldLocation, EAeroZoneId& OutZone, float& OutDistanceCm) const;

	/** Highest-priority zone containing the point. Returns false when the point is outside every zone. */
	UFUNCTION(BlueprintPure, Category = "AeroSentinel|Region")
	bool TryGetZoneAtLocation(const FVector& WorldLocation, EAeroZoneId& OutZone) const;

	/** Convenience wrapper returning EAeroZoneId::None when outside every zone. */
	UFUNCTION(BlueprintPure, Category = "AeroSentinel|Region")
	EAeroZoneId GetZoneAtLocation(const FVector& WorldLocation) const;

	/**
	 * How tightly the five zones cover the landscape, for verification. Returns the share of a grid
	 * over GridBounds that falls inside some zone, and the worst miss distance in cm.
	 *
	 * Zone placement used to be unverifiable without flying the level: a box could be moved and nothing
	 * reported that its neighbours no longer met it. Callable from a console-driven check after moving one.
	 */
	UFUNCTION(BlueprintCallable, Category = "AeroSentinel|Region")
	void ReportZoneCoverage(const FBox& GridBounds, int32 SamplesPerAxis) const;

	/** The volume actor backing a zone, or null when the level has no such zone. */
	UFUNCTION(BlueprintPure, Category = "AeroSentinel|Region")
	AAeroZoneVolume* GetZoneVolume(EAeroZoneId ZoneId) const;

	UFUNCTION(BlueprintPure, Category = "AeroSentinel|Region")
	FBox GetZoneBounds(EAeroZoneId ZoneId) const;

	UFUNCTION(BlueprintPure, Category = "AeroSentinel|Region")
	FVector GetZoneCenter(EAeroZoneId ZoneId) const;

	/** Every zone id that actually has a volume in this world, excluding None. */
	UFUNCTION(BlueprintCallable, Category = "AeroSentinel|Region")
	void GetAllZoneIds(TArray<EAeroZoneId>& OutZones) const;

	UFUNCTION(BlueprintPure, Category = "AeroSentinel|Region")
	int32 GetZoneCount() const;

	/** Enum entry name, e.g. "RiverFloodplain" - the exact string written as region_id. */
	UFUNCTION(BlueprintPure, Category = "AeroSentinel|Region")
	static FString ZoneIdToName(EAeroZoneId ZoneId);

private:
	void CollectZones(TArray<AAeroZoneVolume*>& OutZones) const;
};
