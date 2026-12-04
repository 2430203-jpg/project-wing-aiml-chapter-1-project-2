// Copyright AeroSentinel. All Rights Reserved.

#include "World/AeroRegionSubsystem.h"

#include "EngineUtils.h"
#include "Engine/World.h"
#include "Components/BoxComponent.h"
#include "Core/AeroLog.h"
#include "World/AeroZoneVolume.h"

namespace
{
	/**
	 * Distance from a world point to a zone's oriented box, cm. Zero inside the box.
	 *
	 * Measured in the box's local frame for the same reason ContainsLocation is: the axis-aligned
	 * bounds of the 45-degree river band enclose roughly four times its area, so a distance taken from
	 * those bounds would attribute a point hundreds of metres away to the river.
	 */
	float DistanceToZoneCm(const AAeroZoneVolume* Zone, const FVector& WorldLocation)
	{
		if (Zone == nullptr || Zone->ZoneBounds == nullptr)
		{
			return TNumericLimits<float>::Max();
		}

		const FTransform& BoxTransform = Zone->ZoneBounds->GetComponentTransform();
		const FVector Local = BoxTransform.InverseTransformPosition(WorldLocation);
		const FVector Extent = Zone->ZoneBounds->GetUnscaledBoxExtent();
		const FVector Clamped(
			FMath::Clamp(Local.X, -Extent.X, Extent.X),
			FMath::Clamp(Local.Y, -Extent.Y, Extent.Y),
			FMath::Clamp(Local.Z, -Extent.Z, Extent.Z));

		return static_cast<float>((Local - Clamped).Size());
	}
}

bool UAeroRegionSubsystem::DoesSupportWorldType(const EWorldType::Type WorldType) const
{
	return WorldType == EWorldType::Game
		|| WorldType == EWorldType::PIE
		|| WorldType == EWorldType::Editor;
}

void UAeroRegionSubsystem::CollectZones(TArray<AAeroZoneVolume*>& OutZones) const
{
	OutZones.Reset();

	UWorld* World = GetWorld();
	if (World == nullptr)
	{
		return;
	}

	for (TActorIterator<AAeroZoneVolume> It(World); It; ++It)
	{
		AAeroZoneVolume* Zone = *It;
		if (IsValid(Zone) && Zone->ZoneId != EAeroZoneId::None)
		{
			OutZones.Add(Zone);
		}
	}
}

bool UAeroRegionSubsystem::TryGetZoneAtLocation(const FVector& WorldLocation, EAeroZoneId& OutZone) const
{
	TArray<AAeroZoneVolume*> Zones;
	CollectZones(Zones);

	AAeroZoneVolume* Best = nullptr;
	for (AAeroZoneVolume* Zone : Zones)
	{
		if (!Zone->ContainsLocation(WorldLocation))
		{
			continue;
		}

		// Ties are broken by zone id, not by actor iteration order: two equal-priority zones that
		// overlap must resolve the same way in every query, or the same point answers differently
		// depending on the order the level happened to load its actors in.
		if (Best == nullptr || Zone->Priority > Best->Priority
			|| (Zone->Priority == Best->Priority && Zone->ZoneId < Best->ZoneId))
		{
			Best = Zone;
		}
	}

	if (Best == nullptr)
	{
		OutZone = EAeroZoneId::None;
		return false;
	}

	OutZone = Best->ZoneId;
	return true;
}

EAeroZoneId UAeroRegionSubsystem::GetZoneAtLocation(const FVector& WorldLocation) const
{
	EAeroZoneId Found = EAeroZoneId::None;
	TryGetZoneAtLocation(WorldLocation, Found);
	return Found;
}

bool UAeroRegionSubsystem::ResolveNearestZone(const FVector& WorldLocation, EAeroZoneId& OutZone, float& OutDistanceCm) const
{
	OutZone = EAeroZoneId::None;
	OutDistanceCm = TNumericLimits<float>::Max();

	TArray<AAeroZoneVolume*> Zones;
	CollectZones(Zones);

	AAeroZoneVolume* Best = nullptr;
	float BestDistance = TNumericLimits<float>::Max();

	for (AAeroZoneVolume* Zone : Zones)
	{
		const float Distance = DistanceToZoneCm(Zone, WorldLocation);
		if (Best == nullptr || Distance < BestDistance
			|| (Distance == BestDistance && Zone->ZoneId < Best->ZoneId))
		{
			Best = Zone;
			BestDistance = Distance;
		}
	}

	if (Best == nullptr)
	{
		return false;
	}

	OutZone = Best->ZoneId;
	OutDistanceCm = BestDistance;
	return true;
}

void UAeroRegionSubsystem::ReportZoneCoverage(const FBox& GridBounds, int32 SamplesPerAxis) const
{
	TArray<AAeroZoneVolume*> Zones;
	CollectZones(Zones);

	const int32 Samples = FMath::Max(SamplesPerAxis, 2);
	const int32 CellCount = Samples * Samples;
	int32 InsideCount = 0;
	float WorstMissCm = 0.0f;

	for (int32 Row = 0; Row < Samples; ++Row)
	{
		for (int32 Column = 0; Column < Samples; ++Column)
		{
			// Edge-to-edge inclusive so the probe reports the corners, which is where a tiling gap shows
			// up first rather than somewhere inside a zone that would mask it.
			const float AlphaX = static_cast<float>(Row) / static_cast<float>(Samples - 1);
			const float AlphaY = static_cast<float>(Column) / static_cast<float>(Samples - 1);
			const FVector Point(
				FMath::Lerp(GridBounds.Min.X, GridBounds.Max.X, AlphaX),
				FMath::Lerp(GridBounds.Min.Y, GridBounds.Max.Y, AlphaY),
				GridBounds.GetCenter().Z);

			EAeroZoneId Zone = EAeroZoneId::None;
			if (TryGetZoneAtLocation(Point, Zone))
			{
				++InsideCount;
				continue;
			}

			EAeroZoneId Nearest = EAeroZoneId::None;
			float MissCm = 0.0f;
			if (ResolveNearestZone(Point, Nearest, MissCm))
			{
				WorstMissCm = FMath::Max(WorstMissCm, MissCm);
			}
		}
	}

	UE_LOG(LogAeroSentinel, Log,
		TEXT("Zone coverage over %s: %d/%d sample(s) inside a zone (%.0f%%), worst miss %.0f cm, %d zone(s) loaded"),
		*GridBounds.ToString(), InsideCount, CellCount,
		100.0f * static_cast<float>(InsideCount) / static_cast<float>(FMath::Max(CellCount, 1)),
		WorstMissCm, Zones.Num());
}

AAeroZoneVolume* UAeroRegionSubsystem::GetZoneVolume(EAeroZoneId ZoneId) const
{
	if (ZoneId == EAeroZoneId::None)
	{
		return nullptr;
	}

	TArray<AAeroZoneVolume*> Zones;
	CollectZones(Zones);

	for (AAeroZoneVolume* Zone : Zones)
	{
		if (Zone->ZoneId == ZoneId)
		{
			return Zone;
		}
	}

	return nullptr;
}

FBox UAeroRegionSubsystem::GetZoneBounds(EAeroZoneId ZoneId) const
{
	const AAeroZoneVolume* Zone = GetZoneVolume(ZoneId);
	return Zone != nullptr ? Zone->GetZoneBounds() : FBox(ForceInit);
}

FVector UAeroRegionSubsystem::GetZoneCenter(EAeroZoneId ZoneId) const
{
	const FBox Bounds = GetZoneBounds(ZoneId);
	return Bounds.IsValid != 0 ? Bounds.GetCenter() : FVector::ZeroVector;
}

void UAeroRegionSubsystem::GetAllZoneIds(TArray<EAeroZoneId>& OutZones) const
{
	OutZones.Reset();

	TArray<AAeroZoneVolume*> Zones;
	CollectZones(Zones);

	for (const AAeroZoneVolume* Zone : Zones)
	{
		OutZones.AddUnique(Zone->ZoneId);
	}
}

int32 UAeroRegionSubsystem::GetZoneCount() const
{
	TArray<AAeroZoneVolume*> Zones;
	CollectZones(Zones);
	return Zones.Num();
}

FString UAeroRegionSubsystem::ZoneIdToName(EAeroZoneId ZoneId)
{
	const UEnum* Enum = StaticEnum<EAeroZoneId>();
	if (Enum == nullptr)
	{
		return TEXT("None");
	}

	return Enum->GetNameStringByValue(static_cast<int64>(ZoneId));
}
