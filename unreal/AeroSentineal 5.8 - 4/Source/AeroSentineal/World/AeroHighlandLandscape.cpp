// Copyright AeroSentinel. All Rights Reserved.
#include "World/AeroHighlandLandscape.h"
#include "Components/DecalComponent.h"
#include "Core/AeroGeoSubsystem.h"
#include "Core/AeroSimClockSubsystem.h"
#include "Disaster/AeroDisasterSubsystem.h"
#include "HAL/IConsoleManager.h"
#include "Materials/MaterialInstanceDynamic.h"

#include "Components/InstancedStaticMeshComponent.h"
#include "Core/AeroLog.h"
#include "Drone/AeroDockingStation.h"
#include "Engine/StaticMesh.h"
#include "Engine/World.h"
#include "EngineUtils.h"
#include "LandscapeHeightfieldCollisionComponent.h"
#include "Materials/MaterialInterface.h"
#include "Misc/App.h"
#include "ProceduralMeshComponent.h"
#include "TimerManager.h"
#include "UObject/ConstructorHelpers.h"
#include "World/AeroRegionSubsystem.h"
#include "World/AeroZoneVolume.h"

namespace
{
	// Shallow surface stores in mm with compressed drainage times for a playable storm exercise.
	constexpr double SlopeCapacity = 1.0, GullyCapacity = 1.2;
	constexpr double SlopeDrainSeconds = 120, GullyDrainSeconds = 240;

	FAutoConsoleCommand SoilStatus(TEXT("aero.Soil"), TEXT("aero.Soil status | slide on | slide off"),
		FConsoleCommandWithWorldArgsAndOutputDeviceDelegate::CreateLambda(
			[](const TArray<FString>& Args, UWorld* World, FOutputDevice& Out)
			{
				if (auto* Hills = AAeroHighlandLandscape::ForWorld(World)) Hills->SoilCommand(Args, Out);
				else Out.Log(TEXT("Play L_AeroValley with the Darjeeling profile enabled."));
			}));
}

AAeroHighlandLandscape* AAeroHighlandLandscape::ForWorld(UWorld* World)
{
	const auto* Geo = World ? World->GetSubsystem<UAeroGeoSubsystem>() : nullptr;
	return Geo && IsValid(Geo->Highlands) ? Geo->Highlands.Get() : nullptr;
}

AAeroHighlandLandscape::AAeroHighlandLandscape()
{
	PrimaryActorTick.bCanEverTick = false;
	Ridges = CreateDefaultSubobject<UProceduralMeshComponent>(TEXT("Ridges"));
	SetRootComponent(Ridges);
	Ridges->SetCollisionEnabled(ECollisionEnabled::NoCollision);
	Ridges->SetCastShadow(false);
	static ConstructorHelpers::FObjectFinder<UMaterialInterface> RidgeMaterial(
		TEXT("/Game/AeroSentinel/World/Highlands/M_HighlandRidgeStrata.M_HighlandRidgeStrata"));
	Ridges->SetMaterial(0, RidgeMaterial.Object);

	Tea = CreateDefaultSubobject<UInstancedStaticMeshComponent>(TEXT("TeaRows"));
	StreamRocks = CreateDefaultSubobject<UInstancedStaticMeshComponent>(TEXT("GullyStones"));
	for (UInstancedStaticMeshComponent* Group : {Tea.Get(), StreamRocks.Get()})
	{
		Group->SetupAttachment(Ridges);
		Group->SetCollisionEnabled(ECollisionEnabled::NoCollision);
		Group->SetGenerateOverlapEvents(false);
		Group->SetCastShadow(false);
		Group->SetCullDistances(55000, 80000);
	}
	static ConstructorHelpers::FObjectFinder<UStaticMesh> Shrub(
		TEXT("/Game/AeroSentinel/World/Vegetation/SM_Veg_Broadleaf.SM_Veg_Broadleaf"));
	static ConstructorHelpers::FObjectFinder<UStaticMesh> Stone(
		TEXT("/Game/AeroSentinel/World/Vegetation/SM_Veg_Boulder.SM_Veg_Boulder"));
	Tea->SetStaticMesh(Shrub.Object);
	StreamRocks->SetStaticMesh(Stone.Object);
	static ConstructorHelpers::FObjectFinder<UMaterialInterface> WetSoil(
		TEXT("/Game/AeroSentinel/World/Highlands/M_HighlandWetSoil.M_HighlandWetSoil"));
	for (int32 I = 0; I < 2; ++I)
	{
		WetGround[I] = CreateDefaultSubobject<UDecalComponent>(I == 0 ? TEXT("DockSoil") : TEXT("HillSoil"));
		WetGround[I]->SetupAttachment(Ridges);
		WetGround[I]->SetRelativeRotation(FRotator(-90, 0, 0));
		WetGround[I]->DecalSize = FVector(4500, 4800, 4800);
		WetGround[I]->SetDecalMaterial(WetSoil.Object);
		WetGround[I]->SetVisibility(false);
	}
}

bool AAeroHighlandLandscape::TraceTerrain(UWorld& World, const FVector& Position, FHitResult& Hit)
{
	TArray<FHitResult> Hits;
	const FVector Vertical(0, 0, 300000);
	World.LineTraceMultiByObjectType(Hits, Position + Vertical, Position - Vertical,
		FCollisionObjectQueryParams(ECC_WorldStatic));
	for (const FHitResult& Candidate : Hits)
	{
		if (Cast<ULandscapeHeightfieldCollisionComponent>(Candidate.GetComponent()))
		{
			Hit = Candidate;
			return true;
		}
	}
	return false;
}

void AAeroHighlandLandscape::BeginPlay()
{
	Super::BeginPlay();
	if (GetNetMode() != NM_DedicatedServer && FApp::CanEverRender()) BuildRidges();
	GetWorldTimerManager().SetTimer(PlantTimer, this, &AAeroHighlandLandscape::PlantRows, 0.16f, false);
}

void AAeroHighlandLandscape::BuildRidges()
{
	// The first ring meets the edge of the 2016 m square flight landscape below its surface.
	// Two crests with offset spurs leave open drainage valleys through the skyline.
	constexpr int32 Sectors = 144;
	constexpr int32 Rings = 27;
	TArray<FVector> Vertices, Normals;
	TArray<int32> Indices;
	TArray<FLinearColor> Colors;
	for (int32 Row = 0; Row < Rings; ++Row)
	{
		const float DistanceM = 120.0f * Row;
		for (int32 Col = 0; Col < Sectors; ++Col)
		{
			const float Angle = 2.0f * PI * Col / Sectors;
			const FVector2D Ray(FMath::Cos(Angle), FMath::Sin(Angle));
			const float Radius = 990.0f / FMath::Max(FMath::Abs(Ray.X), FMath::Abs(Ray.Y)) + DistanceM;
			const FVector2D XY = Ray * Radius;
			const float Noise = FMath::PerlinNoise2D(XY / 510.0f);
			const float Notch = 0.54f + 0.46f * FMath::Square(FMath::Sin(Angle * 2.0f + 0.4f));
			auto Crest = [DistanceM](float Centre, float Width)
			{
				return FMath::Exp(-FMath::Square((DistanceM - Centre) / Width));
			};
			const float Rise = 580 * Crest(1050 + 220 * FMath::Sin(3 * Angle), 520)
				+ 1180 * Crest(2670 + 280 * FMath::Cos(5 * Angle), 750);
			const float HeightM = -100 + Notch * Rise * (1 + 0.38f * Noise);
			Vertices.Add(FVector((1008 + XY.X) * 100, (1008 + XY.Y) * 100, HeightM * 100));
			const float Haze = FMath::Clamp(DistanceM / 3700.0f + Noise * 0.24f, 0.0f, 1.0f);
			Colors.Add(FMath::Lerp(FLinearColor(0.035f, 0.09f, 0.052f),
				FLinearColor(0.13f, 0.22f, 0.24f), Haze));
		}
	}
	for (int32 Row = 0; Row < Rings; ++Row)
	{
		for (int32 Col = 0; Col < Sectors; ++Col)
		{
			const int32 I = Row * Sectors + Col;
			const int32 J = Row * Sectors + (Col + 1) % Sectors;
			const FVector Across = Vertices[J] - Vertices[Row * Sectors + (Col + Sectors - 1) % Sectors];
			const FVector Out = Vertices[FMath::Min(Row + 1, Rings - 1) * Sectors + Col]
				- Vertices[FMath::Max(Row - 1, 0) * Sectors + Col];
			Normals.Add(FVector::CrossProduct(Out, Across).GetSafeNormal());
			if (Row + 1 < Rings)
			{
				Indices.Append({I, J, I + Sectors, J, J + Sectors, I + Sectors});
			}
		}
	}
	Ridges->CreateMeshSection_LinearColor(0, Vertices, Indices, Normals, {}, Colors, {}, false);
}

bool AAeroHighlandLandscape::FindPlot(int32 Index, FHitResult& Centre) const
{
	UWorld* World = GetWorld();
	FVector Anchor;
	if (Index == 0)
	{
		TActorIterator<AAeroDockingStation> Dock(World);
		if (!Dock) return false;
		Anchor = Dock->GetActorLocation();
	}
	else
	{
		const auto* Regions = World->GetSubsystem<UAeroRegionSubsystem>();
		const auto* Hill = Regions ? Regions->GetZoneVolume(EAeroZoneId::Hilly) : nullptr;
		if (!Hill) return false;
		Anchor = Hill->GetZoneCenter();
	}
	// Prefer a slope near the landmark. Keep the plot clear of the pad and the flight corridor.
	double BestSlope = -1;
	for (int32 N = 0; N < 6; ++N)
	{
		const double Angle = N * PI / 3;
		const FVector Site = Anchor + FVector(FMath::Cos(Angle), FMath::Sin(Angle), 0) * 9500;
		FHitResult Hit;
		if (TraceTerrain(*World, Site, Hit) && Hit.ImpactNormal.SizeSquared2D() > BestSlope)
		{
			BestSlope = Hit.ImpactNormal.SizeSquared2D();
			Centre = Hit;
		}
	}
	return BestSlope >= 0;
}

void AAeroHighlandLandscape::PlantRows()
{
	constexpr int32 RowCount = 15;
	bool bWaiting = false;
	bool bPlanting = false;
	for (int32 Index = 0; Index < UE_ARRAY_COUNT(Plots); ++Index)
	{
		FTeaPlot& Plot = Plots[Index];
		if (Plot.NextRow >= RowCount) continue;
		if (Plot.Uphill.IsZero())
		{
			FHitResult Centre;
			if (!FindPlot(Index, Centre))
			{
				bWaiting = true;
				continue;
			}
			Plot.Centre = Centre.ImpactPoint;
			Plot.Uphill = -Centre.ImpactNormal.GetSafeNormal2D();
			if (Plot.Uphill.IsNearlyZero()) Plot.Uphill = FVector::ForwardVector;
			if (GetNetMode() == NM_DedicatedServer || !FApp::CanEverRender())
			{
				Plot.NextRow = RowCount;
				continue;
			}
			WetGround[Index]->SetWorldLocation(Plot.Centre);
			WetMaterial[Index] = WetGround[Index]->CreateDynamicMaterialInstance();
			if (auto* Mat = WetMaterial[Index].Get())
			{
				Mat->SetVectorParameterValue(TEXT("PlotCentre"), FLinearColor(Plot.Centre));
				Mat->SetVectorParameterValue(TEXT("Uphill"), FLinearColor(Plot.Uphill));
				Mat->SetScalarParameterValue(TEXT("PlotIndex"), Index);
			}
		}
		const FVector Along(-Plot.Uphill.Y, Plot.Uphill.X, 0);
		const float Offset = (Plot.NextRow - 7) * 365.0f;
		const float Gully = 450.0f * FMath::Sin(Plot.NextRow * 0.3f);
		TArray<FTransform> Bushes, Stones;
		for (int32 Col = -15; Col <= 15; ++Col)
		{
			const float Lane = Col * 225.0f;
			const float Bend = 240.0f * FMath::Sin(Lane / 2000.0f + Index);
			const bool bInGully = FMath::Abs(Lane - Gully) < 280;
			if (bInGully && FMath::Abs(Lane - Gully) > 115) continue;
			FHitResult Hit;
			if (!TraceTerrain(*GetWorld(), Plot.Centre + Along * Lane + Plot.Uphill * (Offset + Bend), Hit)) continue;
			const UStaticMesh* Mesh = (bInGully ? StreamRocks : Tea)->GetStaticMesh();
			if (!Mesh) continue;
			FRandomStream Random(1703 + Index * 800 + Plot.NextRow * 31 + Col);
			const FBox Bounds = Mesh->GetBoundingBox();
			const FVector Size = Bounds.GetSize().ComponentMax(FVector(1));
			const FVector Shape = bInGully ? FVector(150, 100, 65) : FVector(245, 160, 115);
			const FVector Scale = Shape / Size * Random.FRandRange(0.85f, 1.15f);
			const FRotator Rotation(0, Along.Rotation().Yaw + Random.FRandRange(-12, 12), 0);
			const FVector Base(Bounds.GetCenter().X, Bounds.GetCenter().Y, Bounds.Min.Z);
			const FVector Position = Hit.ImpactPoint - Rotation.RotateVector(Base * Scale);
			(bInGully ? Stones : Bushes).Emplace(Rotation, Position, Scale);
		}
		Tea->AddInstances(Bushes, false, true, false);
		StreamRocks->AddInstances(Stones, false, true, false);
		bPlanting |= ++Plot.NextRow < RowCount;
	}
	if (bWaiting || bPlanting)
	{
		GetWorldTimerManager().SetTimer(PlantTimer, this, &AAeroHighlandLandscape::PlantRows,
			bPlanting ? 0.16f : 2.0f, false);
	}
	else
	{
		UE_LOG(LogAeroSentinel, Log, TEXT("Highland plots ready: %d tea bushes, %d gully stones"),
			Tea->GetInstanceCount(), StreamRocks->GetInstanceCount());
	}
}

void AAeroHighlandLandscape::ResetSurfaceWater()
{
	SlopeWaterMm = GullyWaterMm = SaturatedSeconds = NextSlideCheck = VisualElapsed = 0;
	bSlideTriggered = false;
	UpdateWetGround();
}

void AAeroHighlandLandscape::AdvanceSurfaceWater(double RainMmH, double Seconds)
{
	const double RainMm = FMath::Max(0.0, RainMmH) * Seconds / 3600.0;
	const double Drain = SlopeWaterMm * (1 - FMath::Exp(-Seconds / SlopeDrainSeconds));
	const double NewSlope = SlopeWaterMm + 0.75 * RainMm - Drain;
	SlopeWaterMm = FMath::Clamp(NewSlope, 0.0, SlopeCapacity);
	// The narrower channel receives its own rain, hillslope runoff, drainage and overflow.
	GullyWaterMm = FMath::Clamp(GullyWaterMm * FMath::Exp(-Seconds / GullyDrainSeconds)
		+ 1.25 * RainMm + Drain + FMath::Max(0.0, NewSlope - SlopeCapacity), 0.0, GullyCapacity);
	VisualElapsed += Seconds;
	if (VisualElapsed >= 0.5)
	{
		UpdateWetGround();
		VisualElapsed = 0;
	}
	if (SlopeWaterMm < 0.10) bSlideTriggered = false;
	SaturatedSeconds = bSlideEnabled && SlopeWaterMm >= 0.25 ? SaturatedSeconds + Seconds : 0;
	NextSlideCheck -= Seconds;
	if (!bSlideTriggered && SaturatedSeconds >= 12 && NextSlideCheck <= 0)
	{
		NextSlideCheck = 2;
		if (!Plots[1].Uphill.IsZero())
		{
			if (auto* Disasters = GetWorld()->GetSubsystem<UAeroDisasterSubsystem>())
				bSlideTriggered = Disasters->StartRainLandslide(Plots[1].Centre);
		}
	}
}

void AAeroHighlandLandscape::UpdateWetGround()
{
	for (int32 I = 0; I < 2; ++I)
	{
		if (!WetMaterial[I]) continue;
		const bool bWet = GullyWaterMm > 0.005 || SlopeWaterMm > 0.005;
		if (WetGround[I]->IsVisible() != bWet) WetGround[I]->SetVisibility(bWet);
		if (!bWet) continue;
		WetMaterial[I]->SetScalarParameterValue(TEXT("SlopeWet"), SlopeWaterMm / SlopeCapacity);
		WetMaterial[I]->SetScalarParameterValue(TEXT("GullyWet"), GullyWaterMm / GullyCapacity);
	}
}

bool AAeroHighlandLandscape::SampleSurfaceWater(const FVector& Site, bool& bGully, double& StoredMm, double& Wetness) const
{
	bGully = false;
	bool bInPlot = false;
	for (int32 I = 0; I < 2; ++I)
	{
		const auto& Plot = Plots[I];
		if (Plot.Uphill.IsZero()) continue;
		const FVector Delta = Site - Plot.Centre;
		const double Lane = FVector::DotProduct(Delta, FVector(-Plot.Uphill.Y, Plot.Uphill.X, 0));
		const double Offset = FVector::DotProduct(Delta, Plot.Uphill) - 240 * FMath::Sin(Lane / 2000 + I);
		if (FMath::Abs(Lane) > 3550 || FMath::Abs(Offset) > 2700) continue;
		bInPlot = true;
		bGully = FMath::Abs(Lane - 450 * FMath::Sin((Offset / 365 + 7) * 0.3)) < 280;
		break;
	}
	if (!bInPlot)
	{
		const auto* Regions = GetWorld()->GetSubsystem<UAeroRegionSubsystem>();
		if (!Regions || !Regions->GetZoneBounds(EAeroZoneId::Hilly).IsInsideXY(Site)) return false;
	}
	StoredMm = bGully ? GullyWaterMm : SlopeWaterMm;
	Wetness = StoredMm / (bGully ? GullyCapacity : SlopeCapacity);
	return true;
}

void AAeroHighlandLandscape::SoilCommand(const TArray<FString>& Args, FOutputDevice& Out)
{
	if (Args.Num() == 2 && Args[0] == TEXT("slide") && (Args[1] == TEXT("on") || Args[1] == TEXT("off")))
	{
		bSlideEnabled = Args[1] == TEXT("on");
		if (!bSlideEnabled) SaturatedSeconds = 0;
	}
	else if (!Args.IsEmpty() && !(Args.Num() == 1 && Args[0] == TEXT("status")))
	{
		Out.Log(TEXT("Use aero.Soil status | slide on | slide off"));
		return;
	}
	const auto* Clock = GetWorld()->GetSubsystem<UAeroSimClockSubsystem>();
	Out.Logf(TEXT("Soil at %.1f sim s: slope %.4f mm, gully %.4f mm; slide %s, triggered %s."),
		Clock ? Clock->GetSimulationSeconds() : 0.0, SlopeWaterMm, GullyWaterMm,
		bSlideEnabled ? TEXT("on") : TEXT("off"), bSlideTriggered ? TEXT("yes") : TEXT("no"));
}
