
#include "DroneActor.h"
#include "Components/StaticMeshComponent.h"
#include "UObject/ConstructorHelpers.h"

ADroneActor::ADroneActor()
{
    PrimaryActorTick.bCanEverTick = true;

    DroneMesh = CreateDefaultSubobject<UStaticMeshComponent>(TEXT("DroneMesh"));
    RootComponent = DroneMesh;

    static ConstructorHelpers::FObjectFinder<UStaticMesh> CubeMesh(
        TEXT("/Engine/BasicShapes/Cube.Cube")
    );

    if (CubeMesh.Succeeded())
    {
        DroneMesh->SetStaticMesh(CubeMesh.Object);
        DroneMesh->SetWorldScale3D(FVector(1.0f, 0.5f, 0.2f));
    }
}

void ADroneActor::BeginPlay()
{
    Super::BeginPlay();
    TestMockDrone.FlyTo(FVector(1000.0f, 0.0f, 300.0f));
    if (DroneMesh)
    {
        DroneMesh->SetSimulatePhysics(true);
        DroneMesh->SetEnableGravity(false);
        DroneMesh->SetCollisionEnabled(ECollisionEnabled::QueryAndPhysics);
        DroneMesh->SetCollisionProfileName(TEXT("PhysicsActor"));
        DroneMesh->SetNotifyRigidBodyCollision(true);

        DroneMesh->OnComponentHit.AddDynamic(
            this,
            &ADroneActor::HandleDroneHit
        );
        DroneMesh->SetPhysicsLinearVelocity(FVector::ZeroVector);
    }

    FlyTo(GetActorLocation() + FVector(100.0f, 0.0f, 30.0f));
}


void ADroneActor::Tick(float DeltaTime)
{
    Super::Tick(DeltaTime);
    TestMockDrone.Update(DeltaTime);

    static int32 MockLogCounter = 0;

    if (++MockLogCounter >= 30)
    {
        MockLogCounter = 0;

        UE_LOG(LogTemp, Warning,
            TEXT("Mock Position: %s | Battery: %.2f"),
            *TestMockDrone.GetPosition().ToString(),
            TestMockDrone.GetBatteryLevel());
    }
    if (!DroneMesh || !bIsMoving)
    {
        return;
    }
    // Drain battery while the drone is moving
    CurrentBatteryLevel = FMath::Max(
        0.0f,
        CurrentBatteryLevel - BatteryDrainPerSecond * DeltaTime
    );

    // Stop the drone when the battery is empty
    if (CurrentBatteryLevel <= 0.0f)
    {
        DroneMesh->SetPhysicsLinearVelocity(FVector::ZeroVector);
        bIsMoving = false;
        return;
    }
    FVector CurrentPosition = DroneMesh->GetComponentLocation();
    FVector ToTarget = TargetLocation - CurrentPosition;

    float Distance = ToTarget.Size();

    // Stop when the drone reaches its destination
    if (Distance < 15.0f)
    {
        DroneMesh->SetPhysicsLinearVelocity(FVector::ZeroVector);
        bIsMoving = false;
        return;
    }
    FVector Direction = ToTarget / Distance;

    // Reduce speed as the drone approaches its target
    float BrakingDeceleration = 300.0f;

    float DesiredSpeed = FMath::Min(
        MovementSpeed,
        FMath::Sqrt(2.0f * BrakingDeceleration * Distance)
    );

    FVector DesiredVelocity = Direction * DesiredSpeed;

    // Smoothly adjust the drone's velocity
    FVector CurrentVelocity = DroneMesh->GetPhysicsLinearVelocity();

    FVector NewVelocity = FMath::VInterpTo(
        CurrentVelocity,
        DesiredVelocity,
        DeltaTime,
        4.0f
    );

    DroneMesh->SetPhysicsLinearVelocity(NewVelocity);
}


void ADroneActor::FlyTo(FVector NewTargetLocation)
{
    TargetLocation = NewTargetLocation;
    bIsMoving = true;
}

FVector ADroneActor::GetDronePosition() const
{
    return DroneMesh ? DroneMesh->GetComponentLocation() : GetActorLocation();
}

FVector ADroneActor::GetDroneVelocity() const
{
    return DroneMesh ? DroneMesh->GetPhysicsLinearVelocity() : FVector::ZeroVector;
}

float ADroneActor::GetBatteryLevel() const
{
    return CurrentBatteryLevel;
}
void ADroneActor::HandleDroneHit(
    UPrimitiveComponent* HitComponent,
    AActor* OtherActor,
    UPrimitiveComponent* OtherComp,
    FVector NormalImpulse,
    const FHitResult& Hit
)
{
    if (OtherActor && OtherActor != this)
    {
        DroneMesh->SetPhysicsLinearVelocity(FVector::ZeroVector);
        bIsMoving = false;

        UE_LOG(LogTemp, Warning, TEXT("Drone collision detected!"));
    }
}
