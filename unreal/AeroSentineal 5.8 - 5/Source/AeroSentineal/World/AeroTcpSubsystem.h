
#pragma once

#include "CoreMinimal.h"
#include "Containers/Ticker.h"
#include "Subsystems/GameInstanceSubsystem.h"
#include "AeroTcpSubsystem.generated.h"

class FAeroTcpServer;
class AAeroDronePawn;

UCLASS()
class AEROSENTINEAL_API UAeroTcpSubsystem : public UGameInstanceSubsystem
{
    GENERATED_BODY()

public:
    virtual void Initialize(FSubsystemCollectionBase& Collection) override;
    virtual void Deinitialize() override;

private:
    // Processes incoming TCP requests on the game thread.
    bool ProcessPendingRequests(float DeltaTime);
    // Updates the drone's movement toward an active fly_to destination.
    void UpdateNavigation(float DeltaTime);

    // Finds the drone currently present in the Unreal world.
    AAeroDronePawn* FindDrone() const;

    // TCP server instance.
    FAeroTcpServer* TcpServer = nullptr;

    // Correct ticker handle type for Unreal Engine 5.8.
    FTSTicker::FDelegateHandle RequestTickerHandle;

    static constexpr int32 ServerPort = 5555;
    // Navigation target for the active fly_to request.
    FVector NavigationTarget = FVector::ZeroVector;

    // Whether the drone is currently navigating to a target.
    bool bIsNavigating = false;
    bool bNavigationHolding = false;
    // Requested navigation speed in cm/s.
    float NavigationSpeed = 1000.0f;
};
