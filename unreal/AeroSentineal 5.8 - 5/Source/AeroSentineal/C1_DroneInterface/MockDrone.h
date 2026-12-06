
#pragma once

#include "CoreMinimal.h"

class FMockDrone
{
public:
    FMockDrone();

    void FlyTo(FVector NewTargetLocation);
    void Update(float DeltaTime);

    FVector GetPosition() const;
    FVector GetVelocity() const;
    float GetBatteryLevel() const;

private:
    FVector CurrentPosition;
    FVector CurrentVelocity;
    FVector TargetLocation;

    float MovementSpeed = 100.0f;
    float BatteryLevel = 100.0f;
    float BatteryDrainPerSecond = 0.5f;

    bool bIsMoving = false;
};
