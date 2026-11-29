// Copyright AeroSentinel. All Rights Reserved.

#include "World/AeroWeatherDirector.h"

#include "Components/DirectionalLightComponent.h"
#include "Components/ExponentialHeightFogComponent.h"
#include "Components/LightComponent.h"
#include "Components/SceneComponent.h"
#include "Components/SkyLightComponent.h"
#include "Core/AeroLog.h"
#include "Core/AeroSimClockSubsystem.h"
#include "Engine/DirectionalLight.h"
#include "Engine/ExponentialHeightFog.h"
#include "Engine/SkyLight.h"
#include "EngineUtils.h"
#include "Engine/World.h"
#include "Camera/PlayerCameraManager.h"
#include "GameFramework/PlayerController.h"
#include "NiagaraComponent.h"
#include "NiagaraFunctionLibrary.h"
#include "NiagaraSystem.h"

namespace
{
	FString WeatherPresetToString(EAeroWeatherPreset Preset)
	{
		if (const UEnum* Enum = StaticEnum<EAeroWeatherPreset>())
		{
			return Enum->GetNameStringByValue(static_cast<int64>(Preset));
		}

		return FString::FromInt(static_cast<int32>(Preset));
	}
}

AAeroWeatherDirector::AAeroWeatherDirector()
{
	PrimaryActorTick.bCanEverTick = true;
	PrimaryActorTick.bStartWithTickEnabled = true;

	// The director only holds atmosphere actor references, but it still needs a root
	// component so that level instances have a transform and can be moved in the editor.
	USceneComponent* SceneRoot = CreateDefaultSubobject<USceneComponent>(TEXT("SceneRoot"));
	if (SceneRoot)
	{
		SceneRoot->SetMobility(EComponentMobility::Movable);
		SetRootComponent(SceneRoot);
	}

	BuildDefaultPresets();
	CurrentState = BlendToState = BlendFromState = FAeroWeatherState();
	if (FindPreset(InitialPreset, CurrentState))
	{
		BlendFromState = BlendToState = CurrentState;
		CurrentPreset = TargetPreset = InitialPreset;
	}
}

void AAeroWeatherDirector::BuildDefaultPresets()
{
	if (Presets.Num() > 0)
	{
		return;
	}

	auto Add = [this](EAeroWeatherPreset Preset, float Sun, float Sky, float FogDensity, float Falloff,
		FLinearColor FogColor, float Cloud, float Precip, float Wind, float Temp, float Visibility)
	{
		FAeroWeatherPresetEntry Entry;
		Entry.Preset = Preset;
		Entry.State.SunIntensity = Sun;
		Entry.State.SkyLightIntensity = Sky;
		Entry.State.FogDensity = FogDensity;
		Entry.State.FogHeightFalloff = Falloff;
		Entry.State.FogColor = FogColor;
		Entry.State.CloudCoverage = Cloud;
		Entry.State.PrecipitationMmPerHour = Precip;
		Entry.State.WindSpeedMps = Wind;
		Entry.State.AirTemperatureC = Temp;
		Entry.State.VisibilityMeters = Visibility;
		Presets.Add(Entry);
	};

	Add(EAeroWeatherPreset::Clear,          10.0f, 1.00f, 0.008f, 0.25f, FLinearColor(0.35f, 0.42f, 0.50f), 0.05f,  0.0f,  2.0f, 22.0f, 25000.0f);
	Add(EAeroWeatherPreset::PartlyCloudy,    7.0f, 1.00f, 0.010f, 0.25f, FLinearColor(0.40f, 0.46f, 0.53f), 0.35f,  0.0f,  4.0f, 20.0f, 22000.0f);
	Add(EAeroWeatherPreset::Overcast,        2.5f, 0.90f, 0.015f, 0.22f, FLinearColor(0.46f, 0.50f, 0.55f), 0.80f,  0.0f,  6.0f, 16.0f, 14000.0f);
	Add(EAeroWeatherPreset::Rain,            1.2f, 0.70f, 0.030f, 0.20f, FLinearColor(0.42f, 0.46f, 0.50f), 0.95f,  6.0f,  9.0f, 13.0f,  6000.0f);
	Add(EAeroWeatherPreset::Storm,           0.5f, 0.55f, 0.050f, 0.18f, FLinearColor(0.34f, 0.37f, 0.41f), 1.00f, 25.0f, 20.0f, 11.0f,  2200.0f);
	Add(EAeroWeatherPreset::Fog,             3.0f, 0.85f, 0.090f, 0.40f, FLinearColor(0.62f, 0.65f, 0.68f), 0.50f,  0.0f,  1.0f,  9.0f,   300.0f);
	// Snow carries real precipitation but a sub-freezing temperature, which is what switches the
	// falling phase over from rain to snow in UpdateWeatherFX.
	Add(EAeroWeatherPreset::Snow,            2.0f, 0.95f, 0.025f, 0.22f, FLinearColor(0.58f, 0.62f, 0.68f), 0.95f,  8.0f,  7.0f, -4.0f,  4000.0f);
}

void AAeroWeatherDirector::BeginPlay()
{
	Super::BeginPlay();

	BindAtmosphereActors();
	BindWeatherFX();
	SetWeatherPreset(InitialPreset, 0.0f);
	UpdateWeatherFX(0.0f);
	LastCycleSeconds = 0.0;
}

void AAeroWeatherDirector::BindAtmosphereActors()
{
	SunLight = nullptr;
	SkyLight = nullptr;
	HeightFog = nullptr;

	UWorld* World = GetWorld();
	if (World == nullptr)
	{
		return;
	}

	for (TActorIterator<ADirectionalLight> It(World); It && SunLight == nullptr; ++It)
	{
		SunLight = *It;
	}

	for (TActorIterator<ASkyLight> It(World); It && SkyLight == nullptr; ++It)
	{
		SkyLight = *It;
	}

	for (TActorIterator<AExponentialHeightFog> It(World); It && HeightFog == nullptr; ++It)
	{
		HeightFog = *It;
	}

	UE_LOG(LogAeroSentinel, Log, TEXT("Weather director bound: sun=%s sky=%s fog=%s"),
		SunLight != nullptr ? TEXT("yes") : TEXT("MISSING"),
		SkyLight != nullptr ? TEXT("yes") : TEXT("MISSING"),
		HeightFog != nullptr ? TEXT("yes") : TEXT("MISSING"));
}

bool AAeroWeatherDirector::FindPreset(EAeroWeatherPreset Preset, FAeroWeatherState& OutState) const
{
	for (const FAeroWeatherPresetEntry& Entry : Presets)
	{
		if (Entry.Preset == Preset)
		{
			OutState = Entry.State;
			return true;
		}
	}

	return false;
}

void AAeroWeatherDirector::SetWeatherPreset(EAeroWeatherPreset NewPreset, float BlendSeconds)
{
	// A preset is a whole atmosphere, so choosing one takes the pen back from the manual setters.
	bManualWeatherActive = false;

	FAeroWeatherState Target;
	if (!FindPreset(NewPreset, Target))
	{
		UE_LOG(LogAeroSentinel, Warning, TEXT("Weather preset %s has no entry in the director's table."),
			*WeatherPresetToString(NewPreset));
		return;
	}

	// Atmosphere references are normally resolved in BeginPlay, but the director also has to
	// drive the level from the editor (and from Blueprint/Python before play starts). Bind
	// lazily on first use so the preset never updates state without touching the lights.
	if (SunLight == nullptr || SkyLight == nullptr || HeightFog == nullptr)
	{
		BindAtmosphereActors();
	}

	const float Seconds = BlendSeconds < 0.0f ? DefaultBlendSeconds : BlendSeconds;

	BlendFromState = CurrentState;
	BlendToState = Target;
	TargetPreset = NewPreset;
	BlendElapsed = 0.0f;
	BlendDuration = Seconds;

	if (Seconds <= KINDA_SMALL_NUMBER)
	{
		CurrentState = Target;
		CurrentPreset = NewPreset;
		BlendDuration = 0.0f;
		ApplyCurrentState();
	}

	UE_LOG(LogAeroSentinel, Log, TEXT("Weather -> %s over %.1f s"),
		*WeatherPresetToString(NewPreset), Seconds);
}

FAeroWeatherState AAeroWeatherDirector::BlendStates(const FAeroWeatherState& A, const FAeroWeatherState& B, float Alpha)
{
	FAeroWeatherState Out;
	Out.SunIntensity = FMath::Lerp(A.SunIntensity, B.SunIntensity, Alpha);
	Out.SkyLightIntensity = FMath::Lerp(A.SkyLightIntensity, B.SkyLightIntensity, Alpha);
	Out.FogDensity = FMath::Lerp(A.FogDensity, B.FogDensity, Alpha);
	Out.FogHeightFalloff = FMath::Lerp(A.FogHeightFalloff, B.FogHeightFalloff, Alpha);
	Out.FogColor = FMath::Lerp(A.FogColor, B.FogColor, Alpha);
	Out.CloudCoverage = FMath::Lerp(A.CloudCoverage, B.CloudCoverage, Alpha);
	Out.PrecipitationMmPerHour = FMath::Lerp(A.PrecipitationMmPerHour, B.PrecipitationMmPerHour, Alpha);
	Out.WindSpeedMps = FMath::Lerp(A.WindSpeedMps, B.WindSpeedMps, Alpha);
	Out.AirTemperatureC = FMath::Lerp(A.AirTemperatureC, B.AirTemperatureC, Alpha);
	Out.VisibilityMeters = FMath::Lerp(A.VisibilityMeters, B.VisibilityMeters, Alpha);
	return Out;
}

void AAeroWeatherDirector::ApplyCurrentState()
{
	if (SunLight != nullptr)
	{
		if (ULightComponent* Light = SunLight->GetLightComponent())
		{
			// A strike is a short additive spike on top of whatever the preset asks for, so the flash
			// reads during a blend without disturbing the blended state the sensors are reading.
			Light->SetIntensity(CurrentState.SunIntensity + LightningFlash * LightningSunBoost);
		}
	}

	if (SkyLight != nullptr)
	{
		if (USkyLightComponent* Sky = SkyLight->GetLightComponent())
		{
			Sky->SetIntensity(CurrentState.SkyLightIntensity + LightningFlash * LightningSkyBoost);
		}
	}

	if (HeightFog != nullptr)
	{
		if (UExponentialHeightFogComponent* Fog = HeightFog->GetComponent())
		{
			Fog->SetFogDensity(CurrentState.FogDensity);
			Fog->SetFogHeightFalloff(CurrentState.FogHeightFalloff);
			Fog->SetFogInscatteringColor(CurrentState.FogColor);
		}
	}
}

void AAeroWeatherDirector::AdvanceAutoCycle()
{
	if (!bAutoCycle || Presets.Num() < 2)
	{
		return;
	}

	double NowSeconds = GetWorld() != nullptr ? GetWorld()->GetTimeSeconds() : 0.0;
	if (const UAeroSimClockSubsystem* Clock = GetWorld() != nullptr ? GetWorld()->GetSubsystem<UAeroSimClockSubsystem>() : nullptr)
	{
		NowSeconds = Clock->GetSimulationSeconds();
	}

	if (NowSeconds - LastCycleSeconds < AutoCycleIntervalSeconds)
	{
		return;
	}

	LastCycleSeconds = NowSeconds;

	int32 Index = 0;
	for (int32 i = 0; i < Presets.Num(); ++i)
	{
		if (Presets[i].Preset == TargetPreset)
		{
			Index = (i + 1) % Presets.Num();
			break;
		}
	}

	SetWeatherPreset(Presets[Index].Preset, DefaultBlendSeconds);
}

void AAeroWeatherDirector::SetManualWeatherActive(bool bActive)
{
	if (bManualWeatherActive == bActive)
	{
		return;
	}

	bManualWeatherActive = bActive;

	if (bActive)
	{
		// Freeze the blend where it stands. Finishing the in-flight blend towards its target preset
		// would make taking manual control visibly change the sky, which is the opposite of an override.
		BlendFromState = CurrentState;
		BlendToState = CurrentState;
		BlendElapsed = 0.0f;
		BlendDuration = 0.0f;
		TargetPreset = CurrentPreset;
	}

	UE_LOG(LogAeroSentinel, Log, TEXT("Weather manual override %s"),
		bActive ? TEXT("engaged") : TEXT("released"));
}

void AAeroWeatherDirector::ApplyManualChange()
{
	if (SunLight == nullptr || SkyLight == nullptr || HeightFog == nullptr)
	{
		BindAtmosphereActors();
	}

	// Keep both blend endpoints on the live value, so leaving manual mode cannot resume a stale blend
	// from an atmosphere the user has since overwritten.
	BlendFromState = CurrentState;
	BlendToState = CurrentState;
	BlendElapsed = 0.0f;
	BlendDuration = 0.0f;

	ApplyCurrentState();
}

void AAeroWeatherDirector::SetWindSpeedMps(float NewValue)
{
	CurrentState.WindSpeedMps = FMath::Max(0.0f, NewValue);
	ApplyManualChange();
}

void AAeroWeatherDirector::SetAirTemperatureC(float NewValue)
{
	CurrentState.AirTemperatureC = NewValue;
	ApplyManualChange();
}

void AAeroWeatherDirector::SetPrecipitationMmPerHour(float NewValue)
{
	CurrentState.PrecipitationMmPerHour = FMath::Max(0.0f, NewValue);
	ApplyManualChange();
}

void AAeroWeatherDirector::SetVisibilityMeters(float NewValue)
{
	CurrentState.VisibilityMeters = FMath::Max(0.0f, NewValue);
	ApplyManualChange();
}

void AAeroWeatherDirector::SetCloudCoverage(float NewValue)
{
	CurrentState.CloudCoverage = FMath::Clamp(NewValue, 0.0f, 1.0f);
	ApplyManualChange();
}

void AAeroWeatherDirector::Tick(float DeltaSeconds)
{
	Super::Tick(DeltaSeconds);

	// Manual mode owns the atmosphere: there is no blend to advance, and an auto-cycle would fight
	// the sliders for control of the same state. Only the blend and cycle work is skipped, because
	// the visual weather has to keep following the viewer either way.
	if (!bManualWeatherActive)
	{
		if (IsBlending())
		{
			BlendElapsed = FMath::Min(BlendElapsed + DeltaSeconds, BlendDuration);
			CurrentState = BlendStates(BlendFromState, BlendToState, BlendElapsed / BlendDuration);
			ApplyCurrentState();

			if (BlendElapsed >= BlendDuration)
			{
				CurrentState = BlendToState;
				CurrentPreset = TargetPreset;
			}
		}

		AdvanceAutoCycle();
	}

	UpdateWeatherFX(DeltaSeconds);
}

FVector AAeroWeatherDirector::ResolveFXAnchor() const
{
	// Rain, mist and a cloud ceiling only read as weather around the viewpoint. Anchoring them to the
	// director's own level-placed transform would leave them behind the moment the drone flies off.
	if (const UWorld* World = GetWorld())
	{
		if (const APlayerController* PlayerController = World->GetFirstPlayerController())
		{
			if (const APlayerCameraManager* Camera = PlayerController->PlayerCameraManager)
			{
				return Camera->GetCameraLocation();
			}
		}
	}

	return GetActorLocation();
}

void AAeroWeatherDirector::BindWeatherFX()
{
	if (GetWorld() == nullptr)
	{
		return;
	}

	// One system at a time: a missing asset must cost that one effect, never the other two.
	auto EnsureSystem = [this](TObjectPtr<UNiagaraComponent>& Component, const FSoftObjectPath& Path,
		const TCHAR* ParameterName, const TCHAR* Label)
	{
		if (Component != nullptr)
		{
			return;
		}

		UNiagaraSystem* System = Cast<UNiagaraSystem>(Path.TryLoad());
		if (System == nullptr)
		{
			UE_LOG(LogAeroSentinel, Warning, TEXT("Weather VFX %s not found at %s"), Label, *Path.ToString());
			return;
		}

		UNiagaraComponent* NewComponent = NewObject<UNiagaraComponent>(this);
		NewComponent->SetMobility(EComponentMobility::Movable);
		NewComponent->SetAsset(System);
		// The systems ship with their intensity parameter defaulting to 1, so registration has to
		// happen before activation or every preset would open with a burst of full-strength weather.
		NewComponent->bAutoActivate = false;
		NewComponent->SetupAttachment(GetRootComponent());
		NewComponent->RegisterComponent();
		NewComponent->SetFloatParameter(ParameterName, 0.0f);
		NewComponent->Activate(true);

		Component = NewComponent;
	};

	EnsureSystem(RainFX, RainSystemPath, TEXT("Intensity"), TEXT("rain"));
	EnsureSystem(FogMistFX, FogMistSystemPath, TEXT("Intensity"), TEXT("mist"));
	EnsureSystem(CloudDeckFX, CloudDeckSystemPath, TEXT("Coverage"), TEXT("cloud"));
	EnsureSystem(SnowFX, SnowSystemPath, TEXT("Intensity"), TEXT("snow"));

	UE_LOG(LogAeroSentinel, Log, TEXT("Weather VFX bound: rain=%s mist=%s cloud=%s snow=%s"),
		RainFX != nullptr ? TEXT("yes") : TEXT("MISSING"),
		FogMistFX != nullptr ? TEXT("yes") : TEXT("MISSING"),
		CloudDeckFX != nullptr ? TEXT("yes") : TEXT("MISSING"),
		SnowFX != nullptr ? TEXT("yes") : TEXT("MISSING"));

	// Drop the cached values so the next push always reaches the fresh components.
	RainFXIntensity = -1.0f;
	MistFXIntensity = -1.0f;
	CloudFXCoverage = -1.0f;
	SnowFXIntensity = -1.0f;
}

void AAeroWeatherDirector::UpdateLightning(float DeltaSeconds)
{
	double NowSeconds = GetWorld() != nullptr ? GetWorld()->GetTimeSeconds() : 0.0;
	if (const UAeroSimClockSubsystem* Clock = GetWorld() != nullptr ? GetWorld()->GetSubsystem<UAeroSimClockSubsystem>() : nullptr)
	{
		NowSeconds = Clock->GetSimulationSeconds();
	}

	// Lightning is a threshold effect: a drizzle never produces it, and the strike rate climbs with
	// the rainfall. Below the threshold the timer is kept armed, so a storm strikes soon after it
	// arrives rather than waiting out an interval that started in fair weather.
	if (CurrentState.PrecipitationMmPerHour < LightningMinPrecipitation)
	{
		NextLightningSeconds = NowSeconds;
	}
	else if (NowSeconds >= NextLightningSeconds)
	{
		LightningFlash = 1.0f;
		SpawnLightningBolt();

		const float Severity = FMath::Clamp(
			(CurrentState.PrecipitationMmPerHour - LightningMinPrecipitation) /
				FMath::Max(0.01f, 25.0f - LightningMinPrecipitation),
			0.0f, 1.0f);

		NextLightningSeconds = NowSeconds + FMath::FRandRange(
			FMath::Lerp(9.0f, 2.5f, Severity),
			FMath::Lerp(18.0f, 5.0f, Severity));
	}

	if (LightningFlash > 0.0f)
	{
		LightningFlash = FMath::Max(0.0f, LightningFlash - DeltaSeconds / FMath::Max(0.05f, LightningFlashSeconds));
	}
}

void AAeroWeatherDirector::SpawnLightningBolt()
{
	UWorld* World = GetWorld();
	if (World == nullptr || LightningBoltSystemPath.IsNull())
	{
		return;
	}

	UNiagaraSystem* Bolt = Cast<UNiagaraSystem>(LightningBoltSystemPath.TryLoad());
	if (Bolt == nullptr)
	{
		return;
	}

	// The bolt is a 300 m column standing on its origin, so it is grounded rather than centred on
	// the viewer: a strike lands a few hundred metres out and the whole column is in shot.
	const float Angle = FMath::FRandRange(0.0f, 2.0f * PI);
	const float Distance = FMath::FRandRange(
		FMath::Min(LightningBoltMinDistanceCm, LightningBoltMaxDistanceCm),
		FMath::Max(LightningBoltMinDistanceCm, LightningBoltMaxDistanceCm));

	const FVector Strike = ResolveFXAnchor()
		+ FVector(FMath::Cos(Angle), FMath::Sin(Angle), 0.0f) * Distance
		- FVector(0.0f, 0.0f, 12000.0f);

	UNiagaraFunctionLibrary::SpawnSystemAtLocation(World, Bolt, Strike,
		FRotator(0.0f, FMath::FRandRange(0.0f, 360.0f), 0.0f), FVector(1.0f),
		true, true, ENCPoolMethod::None);
}

void AAeroWeatherDirector::UpdateWeatherFX(float DeltaSeconds)
{
	const bool bWasFlashing = LightningFlash > 0.0f;
	UpdateLightning(DeltaSeconds);
	const bool bIsFlashing = LightningFlash > 0.0f;

	// The strike lives on the lights, so it has to be pushed even when no blend is running. The
	// trailing push is what restores the preset intensity once the envelope has decayed.
	if (bWasFlashing || bIsFlashing)
	{
		ApplyCurrentState();
	}

	if (RainFX == nullptr && FogMistFX == nullptr && CloudDeckFX == nullptr && SnowFX == nullptr)
	{
		return;
	}

	const FVector Anchor = ResolveFXAnchor();

	// Precipitation falls as rain or as snow depending on the air temperature, so the same
	// millimetre count drives exactly one of the two systems and they are never both on screen.
	const bool bFallingAsSnow = CurrentState.AirTemperatureC <= PrecipitationFreezesBelowC;

	if (RainFX != nullptr)
	{
		RainFX->SetWorldLocation(Anchor);

		// 15 mm/h already reads as a downpour at this scale, so the storm preset's 25 mm/h pins it.
		const float Wanted = bFallingAsSnow
			? 0.0f
			: FMath::Clamp(CurrentState.PrecipitationMmPerHour / 15.0f, 0.0f, 1.0f);
		if (!FMath::IsNearlyEqual(Wanted, RainFXIntensity, 0.01f))
		{
			RainFXIntensity = Wanted;
			RainFX->SetFloatParameter(TEXT("Intensity"), Wanted);
		}
	}

	if (SnowFX != nullptr)
	{
		SnowFX->SetWorldLocation(Anchor);

		const float Wanted = bFallingAsSnow
			? FMath::Clamp(CurrentState.PrecipitationMmPerHour / 10.0f, 0.0f, 1.0f)
			: 0.0f;
		if (!FMath::IsNearlyEqual(Wanted, SnowFXIntensity, 0.01f))
		{
			SnowFXIntensity = Wanted;
			SnowFX->SetFloatParameter(TEXT("Intensity"), Wanted);
		}
	}

	if (FogMistFX != nullptr)
	{
		// The mist system spawns 200-1500 cm above its emitter, so dropping it by half that band puts
		// the haze around the viewpoint instead of entirely overhead.
		FogMistFX->SetWorldLocation(Anchor - FVector(0.0, 0.0, 850.0));

		// Clear sits at 0.008 and fog at 0.090, so the ramp is placed between those two extremes and
		// clear weather produces no mist at all.
		const float Wanted = FMath::Clamp((CurrentState.FogDensity - 0.008f) / (0.090f - 0.008f), 0.0f, 1.0f);
		if (!FMath::IsNearlyEqual(Wanted, MistFXIntensity, 0.01f))
		{
			MistFXIntensity = Wanted;
			FogMistFX->SetFloatParameter(TEXT("Intensity"), Wanted);
		}
	}

	if (CloudDeckFX != nullptr)
	{
		CloudDeckFX->SetWorldLocation(Anchor);

		const float Wanted = FMath::Clamp(CurrentState.CloudCoverage, 0.0f, 1.0f);
		if (!FMath::IsNearlyEqual(Wanted, CloudFXCoverage, 0.01f))
		{
			CloudFXCoverage = Wanted;
			CloudDeckFX->SetFloatParameter(TEXT("Coverage"), Wanted);
		}
	}
}

