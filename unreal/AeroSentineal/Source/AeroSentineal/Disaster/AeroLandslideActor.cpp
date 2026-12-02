// Copyright AeroSentinel. All Rights Reserved.

#include "Disaster/AeroLandslideActor.h"

#include "Components/StaticMeshComponent.h"
#include "Engine/StaticMesh.h"
#include "NiagaraComponent.h"
#include "NiagaraSystem.h"
#include "UObject/ConstructorHelpers.h"

AAeroLandslideActor::AAeroLandslideActor()
{
	DisasterType = EAeroDisasterType::Landslide;

	// Slope failure is abrupt: a short trigger, a fast develop, and a long tail of settling debris.
	TriggerDurationSimSeconds = 4.0f;
	DevelopDurationSimSeconds = 90.0f;
	PeakDurationSimSeconds = 150.0f;
	RecedeDurationSimSeconds = 260.0f;

	InitialRadiusCm = 1200.0f;
	MaxRadiusCm = 7000.0f;

	DebrisMass = CreateDefaultSubobject<UStaticMeshComponent>(TEXT("DebrisMass"));
	DebrisMass->SetupAttachment(SceneRoot);
	DebrisMass->SetMobility(EComponentMobility::Movable);
	DebrisMass->SetCollisionEnabled(ECollisionEnabled::NoCollision);
	DebrisMass->SetGenerateOverlapEvents(false);
	DebrisMass->SetVisibility(false);

	static ConstructorHelpers::FObjectFinder<UStaticMesh> Rock(
		TEXT("/Game/AeroSentinel/World/Vegetation/SM_Veg_Boulder.SM_Veg_Boulder"));
	DebrisMass->SetStaticMesh(Rock.Object);

	// The tumbling debris and dust that make the slide read as an event rather than a growing box.
	DebrisFX = CreateDefaultSubobject<UNiagaraComponent>(TEXT("DebrisFX"));
	DebrisFX->SetupAttachment(SceneRoot);
	DebrisFX->SetMobility(EComponentMobility::Movable);
	DebrisFX->bAutoActivate = false;

	static ConstructorHelpers::FObjectFinder<UNiagaraSystem> DebrisSystemFinder(
		TEXT("/Game/AeroSentinel/VFX/NS_AeroLandslideDebris.NS_AeroLandslideDebris"));
	if (DebrisSystemFinder.Succeeded())
	{
		DebrisFX->SetAsset(DebrisSystemFinder.Object);
	}
}

FVector AAeroLandslideActor::GetDebrisFrontLocation() const
{
	const FVector Direction = SlideDirection.GetSafeNormal();
	// The plume and footprint shrink during recession. Deposited debris stays at the toe.
	const float TravelFraction = Phase == EAeroDisasterPhase::Receding || Phase == EAeroDisasterPhase::Terminated
		? 1.0f : SeverityFraction;
	return Origin + Direction * (SlideDistanceCm * TravelFraction);
}

FVector AAeroLandslideActor::GetFootprintCentre() const
{
	// The hazard is where the debris is, not where the slope first gave way.
	return GetDebrisFrontLocation();
}

void AAeroLandslideActor::ApplyDisasterState()
{
	if (!DebrisMass)
	{
		return;
	}

	const bool bVisible = SeverityFraction > KINDA_SMALL_NUMBER;
	DebrisMass->SetVisibility(bVisible);

	if (!bVisible)
	{
		if (DebrisFX != nullptr && DebrisFX->IsActive())
		{
			DebrisFX->Deactivate();
		}

		return;
	}

	const FVector Front = GetDebrisFrontLocation();
	if (const UStaticMesh* Mesh = DebrisMass->GetStaticMesh())
	{
		const FBox Bounds = Mesh->GetBoundingBox();
		const FVector Size = Bounds.GetSize().ComponentMax(FVector(1));
		const FVector Scale = FVector(2 * AffectedRadiusCm, 1.45f * AffectedRadiusCm, DebrisHeightCm) / Size;
		const FQuat Rotation = SlideDirection.ToOrientationQuat();
		const FVector Base(Bounds.GetCenter().X, Bounds.GetCenter().Y, Bounds.Min.Z);
		DebrisMass->SetWorldTransform(FTransform(Rotation, Front - Rotation.RotateVector(Base * Scale), Scale));
	}

	if (DebrisFX != nullptr)
	{
		// The cascade is authored on a 5000 cm footprint pointing along local +X, so the actor's
		// reach scales it and the downslope direction orients it.
		const float CascadeScale = FMath::Max(AffectedRadiusCm, 250.0f) * 2.0f / 5000.0f;
		DebrisFX->SetWorldLocation(Front);
		DebrisFX->SetWorldRotation(FRotator(0.0f, SlideDirection.GetSafeNormal().Rotation().Yaw, 0.0f));
		DebrisFX->SetWorldScale3D(FVector(CascadeScale, CascadeScale, 1.0f));

		if (!DebrisFX->IsActive())
		{
			DebrisFXSeverity = -1.0f;
			DebrisFX->Activate(true);
		}

		if (!FMath::IsNearlyEqual(SeverityFraction, DebrisFXSeverity, 0.01f))
		{
			DebrisFXSeverity = SeverityFraction;
			DebrisFX->SetFloatParameter(TEXT("Severity"), SeverityFraction);
		}
	}
}

FAeroEnvironmentalDelta AAeroLandslideActor::GetEnvironmentalDeltaAt(const FVector& WorldLocation) const
{
	FAeroEnvironmentalDelta Delta;

	const float Falloff = RadialFalloff(WorldLocation);
	if (Falloff <= 0.0f)
	{
		return Delta;
	}

	// Moving rock and soil raises dust; there is no thermal or combustion signature.
	Delta.Pm25DeltaUgPerM3 = PeakPm25DeltaUgPerM3 * SeverityFraction * Falloff;
	Delta.VisibilityLossFraction = PeakVisibilityLossFraction * SeverityFraction * Falloff;

	return Delta;
}
