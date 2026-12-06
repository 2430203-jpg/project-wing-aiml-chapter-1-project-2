
#include "MockDrone.h"

FMockDrone::FMockDrone()
{
    CurrentPosition = FVector::ZeroVector;
    CurrentVelocity = FVector::ZeroVector;
    TargetLocation = FVector::ZeroVector;
}

void FMockDrone::FlyTo(FVector NewTargetLocation)
{
    TargetLocation = NewTargetLocation;
    bIsMoving = true;
}

void FMockDrone::Update(float DeltaTime)
{
    if (DeltaTime <= 0.0f)
    {
        return;
    }

    if (!bIsMoving || BatteryLevel <= 0.0f)
    {
        CurrentVelocity = FVector::ZeroVector;
        bIsMoving = false;
        return;
    }

    FVector Direction = TargetLocation - CurrentPosition;
    float Distance = Direction.Size();

    // Stop when the destination is reached
    if (Distance <= 10.0f)
    {
        CurrentPosition = TargetLocation;
        CurrentVelocity = FVector::ZeroVector;
        bIsMoving = false;
        return;
    }

    // Drain battery during movement
    BatteryLevel = FMath::Max(
        0.0f,
        BatteryLevel - BatteryDrainPerSecond * DeltaTime
    );

    // Stop if the battery becomes empty
    if (BatteryLevel <= 0.0f)
    {
        CurrentVelocity = FVector::ZeroVector;
        bIsMoving = false;
        return;
    }

    Direction.Normalize();

    // Slow down as the drone approaches its destination
    float BrakingDeceleration = 300.0f;

    float DesiredSpeed = FMath::Min(
        MovementSpeed,
        FMath::Sqrt(2.0f * BrakingDeceleration * Distance)
    );

    FVector DesiredVelocity = Direction * DesiredSpeed;

    // Smoothly adjust velocity
    CurrentVelocity = FMath::VInterpTo(
        CurrentVelocity,
        DesiredVelocity,
        DeltaTime,
        4.0f
    );

    FVector Movement = CurrentVelocity * DeltaTime;

    // Prevent the drone from overshooting
    if (Movement.Size() >= Distance)
    {
        CurrentPosition = TargetLocation;
        CurrentVelocity = FVector::ZeroVector;
        bIsMoving = false;
        return;
    }

    CurrentPosition += Movement;
}


FVector FMockDrone::GetPosition() const
{
    return CurrentPosition;
}

FVector FMockDrone::GetVelocity() const
{
    return CurrentVelocity;
}

float FMockDrone::GetBatteryLevel() const
{
    return BatteryLevel;
}
