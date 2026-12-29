// Copyright AeroSentinel. All Rights Reserved.

#include "Drone/AeroBatteryComponent.h"

#include "Core/AeroLog.h"
#include "Core/AeroSimClockSubsystem.h"
#include "Drone/AeroDronePawn.h"
#include "Engine/World.h"

UAeroBatteryComponent::UAeroBatteryComponent()
{
	PrimaryComponentTick.bCanEverTick = false;
}

void UAeroBatteryComponent::BeginPlay()
{
	Super::BeginPlay();

	if (UAeroSimClockSubsystem* Clock = GetWorld()->GetSubsystem<UAeroSimClockSubsystem>())
	{
		Clock->OnEnergySlice.AddUObject(this, &UAeroBatteryComponent::AdvanceBattery);
	}
	// A run always starts with a full pack on the pad.
	RemainingWh = CapacityWh;
	bReserveNotified = false;
	bFullNotified = true;

	UE_LOG(LogAeroSentinel, Log, TEXT("Battery %s: %.1f Wh, return reserve at %.0f%%"),
		*GetName(), CapacityWh, ReturnReserveFraction * 100.0f);
}

void UAeroBatteryComponent::EndPlay(const EEndPlayReason::Type EndPlayReason)
{
	if (UAeroSimClockSubsystem* Clock = GetWorld()->GetSubsystem<UAeroSimClockSubsystem>())
	{
		Clock->OnEnergySlice.RemoveAll(this);
	}
	Super::EndPlay(EndPlayReason);
}

void UAeroBatteryComponent::AdvanceBattery(float DeltaTime)
{
	const AAeroDronePawn* Drone = Cast<AAeroDronePawn>(GetOwner());
	const EAeroDroneState State = Drone ? Drone->GetDroneState() : EAeroDroneState::Docked;

	const bool bExternal = Drone && Drone->IsExternalControlActive();
	const bool bOnPad = !bExternal && (State == EAeroDroneState::Charging || State == EAeroDroneState::Docked);

	if (bOnPad)
	{
		CurrentDrawWatts = -ChargeWatts;
		RemainingWh = FMath::Min(CapacityWh, RemainingWh + ChargeWatts * DeltaTime * TimeScaleMultiplier / 3600.0f);
	}
	else
	{
		switch (bExternal ? EAeroDroneState::Patrolling : State)
		{
		case EAeroDroneState::TakingOff:
		case EAeroDroneState::Ascending:
		case EAeroDroneState::Landing:
			CurrentDrawWatts = ClimbDrainWatts;
			break;

		case EAeroDroneState::Patrolling:
		case EAeroDroneState::Investigating:
		case EAeroDroneState::Returning:
			CurrentDrawWatts = CruiseDrainWatts;
			break;

		case EAeroDroneState::Idle:
			CurrentDrawWatts = IdleDrainWatts;
			break;

		default:
			CurrentDrawWatts = 0.0f;
			break;
		}

		if (FlightLoadWatts >= 0.0f)
		{
			CurrentDrawWatts = FlightLoadWatts;
		}

		RemainingWh = FMath::Max(0.0f, RemainingWh - CurrentDrawWatts * DeltaTime * TimeScaleMultiplier / 3600.0f);
	}

	const float Fraction = GetStateOfChargeFraction();

	if (!bReserveNotified && Fraction <= ReturnReserveFraction)
	{
		bReserveNotified = true;
		bFullNotified = false;
		UE_LOG(LogAeroSentinel, Log, TEXT("Battery %s reached return reserve (%.1f%% of %.1f Wh)"),
			*GetName(), Fraction * 100.0f, CapacityWh);
		OnReserveReached.Broadcast();
	}

	if (!bFullNotified && Fraction >= 0.995f)
	{
		bFullNotified = true;
		bReserveNotified = false;
		UE_LOG(LogAeroSentinel, Log, TEXT("Battery %s fully charged"), *GetName());
		OnFullyCharged.Broadcast();
	}
}

float UAeroBatteryComponent::GetSupplyFraction() const
{
	if (RemainingWh <= KINDA_SMALL_NUMBER)
	{
		return 0.0f;
	}
	// Six lithium-polymer cells: 4.2 V full, a long plateau, and a knee near empty.
	const float Charge = GetStateOfChargeFraction();
	const float CellVolts = Charge > 0.1f
		? FMath::Lerp(3.6f, 4.2f, (Charge - 0.1f) / 0.9f)
		: FMath::Lerp(3.2f, 3.6f, Charge / 0.1f);
	const float OpenVolts = 6.0f * CellVolts;
	const float Sag = FMath::Max(FlightLoadWatts, 0.0f) / OpenVolts * InternalResistanceOhm;
	return FMath::Clamp((OpenVolts - Sag) / 25.2f, 0.0f, 1.0f);
}

float UAeroBatteryComponent::GetStateOfChargeFraction() const
{
	return CapacityWh > KINDA_SMALL_NUMBER ? FMath::Clamp(RemainingWh / CapacityWh, 0.0f, 1.0f) : 0.0f;
}

bool UAeroBatteryComponent::IsReserveReached() const
{
	return GetStateOfChargeFraction() <= ReturnReserveFraction;
}

bool UAeroBatteryComponent::IsFull() const
{
	return GetStateOfChargeFraction() >= 0.995f;
}

void UAeroBatteryComponent::SetStateOfChargeFraction(float Fraction)
{
	RemainingWh = CapacityWh * FMath::Clamp(Fraction, 0.0f, 1.0f);
	bReserveNotified = IsReserveReached();
	bFullNotified = IsFull();
}
