// Copyright AeroSentinel. All Rights Reserved.
#include "Drone/AeroMissionReport.h"

#include "Core/AeroGeoSubsystem.h"
#include "Core/AeroLog.h"
#include "Core/AeroSimClockSubsystem.h"
#include "Core/AeroSimSettings.h"
#include "Disaster/AeroDisasterSubsystem.h"
#include "Dom/JsonObject.h"
#include "Drone/AeroBatteryComponent.h"
#include "Drone/AeroDronePawn.h"
#include "Engine/World.h"
#include "HAL/CriticalSection.h"
#include "HAL/FileManager.h"
#include "Kismet/GameplayStatics.h"
#include "Misc/Paths.h"
#include "Misc/ScopeLock.h"
#include "Sensors/AeroGasSensorComponent.h"
#include "Sensors/AeroRainfallSensorComponent.h"
#include "Sensors/AeroRgbCameraComponent.h"
#include "Sensors/AeroSoilMoistureSensorComponent.h"
#include "Sensors/AeroThermalCameraComponent.h"
#include "Sensors/AeroWaterLevelSensorComponent.h"
#include "Sensors/AeroWeatherSensorComponent.h"
#include "Sensors/AeroRecordWriter.h"
#include "Serialization/Archive.h"

#include <initializer_list>

namespace
{
	FString EscapeCell(const FString& Value)
	{
		return Value.Contains(TEXT(",")) || Value.Contains(TEXT("\"")) || Value.Contains(TEXT("\n")) || Value.Contains(TEXT("\r"))
			? TEXT("\"") + Value.Replace(TEXT("\""), TEXT("\"\"")) + TEXT("\"") : Value;
	}

	struct FCsvRow
	{
		TArray<FString> Columns;
		TArray<FString> Cells;

		void Add(const FString& Name, const FString& Value = FString())
		{
			Columns.Add(Name);
			Cells.Add(EscapeCell(Value));
		}

		void Integer(const FString& Name, int64 Value) { Add(Name, LexToString(Value)); }
		void Bool(const FString& Name, bool bValue) { Add(Name, bValue ? TEXT("true") : TEXT("false")); }
		void Number(const FString& Name, double Value)
		{
			Add(Name, FMath::IsFinite(Value) ? FString::Printf(TEXT("%.9f"), Value) : FString());
		}

		void Measurement(const FJsonObject* Object, const FString& Prefix, std::initializer_list<const TCHAR*> Fields)
		{
			const FString QualifiedPrefix = Prefix + TEXT("_");
			for (const TCHAR* Field : Fields)
			{
				const FString Name = FStringView(Field).StartsWith(QualifiedPrefix) ? FString(Field) : QualifiedPrefix + Field;
				const TSharedPtr<FJsonValue> Value = Object ? Object->TryGetField(Field) : nullptr;
				if (Value && Value->Type == EJson::Number) Number(Name, Value->AsNumber());
				else if (Value && Value->Type == EJson::Boolean) Bool(Name, Value->AsBool());
				else Add(Name, Value && Value->Type == EJson::String ? Value->AsString() : FString());
			}
		}
	};

	TUniquePtr<FArchive> OpenReport(FString& OutPath, int64& OutNumber)
	{
		// Reserve a number and open the file under the same lock, including when two Win64 editors are running.
#if PLATFORM_WINDOWS
		FSystemWideCriticalSection Lock(TEXT("AeroSentinelMissionReports"), FTimespan::FromSeconds(1));
		if (!Lock.IsValid()) return nullptr;
#else
		static FCriticalSection DirectoryMutex;
		FScopeLock Lock(&DirectoryMutex);
#endif
		const FString Directory = FPaths::ConvertRelativePathToFull(FPaths::ProjectSavedDir() / TEXT("Mission_Reports"));
		IFileManager& Files = IFileManager::Get();
		if (!Files.MakeDirectory(*Directory, true) && !Files.DirectoryExists(*Directory)) return nullptr;
		TArray<FString> Existing;
		Files.FindFiles(Existing, *(Directory / TEXT("miss_*.csv")), true, false);
		int64 Highest = 0;
		for (const FString& FileName : Existing)
		{
			FString Token, Date;
			int64 Candidate = 0;
			if (FileName.Mid(5).Split(TEXT("_"), &Token, &Date) && LexTryParseString(Candidate, *Token))
			{
				Highest = FMath::Max(Highest, Candidate);
			}
		}
		if (Highest == MAX_int64) return nullptr;
		OutNumber = Highest + 1;
		const FString Date = FDateTime::Now().ToString(TEXT("%Y-%m-%d"));
		OutPath = Directory / FString::Printf(TEXT("miss_%04lld_%s.csv"), OutNumber, *Date);
		return TUniquePtr<FArchive>(Files.CreateFileWriter(*OutPath, FILEWRITE_NoReplaceExisting | FILEWRITE_AllowRead));
	}
}

FAeroMissionReport::~FAeroMissionReport() = default;

TSharedPtr<FAeroMissionReport> FAeroMissionReport::Start(const AAeroDronePawn& Drone)
{
	const auto* Clock = Drone.GetWorld()->GetSubsystem<UAeroSimClockSubsystem>();
	if (!Clock) return nullptr;
	auto Report = MakeShared<FAeroMissionReport>();
	Report->File = OpenReport(Report->Path, Report->Number);
	if (!Report->File)
	{
		UE_LOG(LogAeroSentinel, Error, TEXT("Could not create a mission CSV in Saved/Mission_Reports: %s"), *Report->Path);
		return nullptr;
	}
	Report->StartedUtc = FDateTime::UtcNow().ToIso8601();
	Report->StartSim = Clock->GetSimulationSeconds();
	if (const auto* Disasters = Drone.GetWorld()->GetSubsystem<UAeroDisasterSubsystem>())
	{
		Report->ScenarioRunId = Disasters->GetScenarioRunId();
		Report->ScenarioSeed = LexToString(Disasters->GetScenarioSeed());
	}
	TInlineComponentArray<UAeroSensorComponent*> Sensors(&Drone);
	for (const UAeroSensorComponent* Sensor : Sensors)
	{
		Report->SensorBaselines.Emplace(Sensor, TPair<int32, int32>(Sensor->SampleCount, Sensor->SkippedCaptureCount));
	}
	UE_LOG(LogAeroSentinel, Log, TEXT("Mission CSV started: %s"), *Report->Path);
	return Report;
}

void FAeroMissionReport::Sample(const AAeroDronePawn& Drone, double SimulationSeconds)
{
	if (File && SimulationSeconds - StartSim + UE_DOUBLE_SMALL_NUMBER >= NextSecond)
	{
		WriteRow(Drone, SimulationSeconds, nullptr);
		++NextSecond;
	}
}

void FAeroMissionReport::Finish(const AAeroDronePawn& Drone, const TCHAR* Reason)
{
	if (!File) return;
	const auto* Clock = Drone.GetWorld()->GetSubsystem<UAeroSimClockSubsystem>();
	if (Clock) WriteRow(Drone, Clock->GetSimulationSeconds(), Reason);
	if (!File) return;
	if (File->Close())
	{
		UE_LOG(LogAeroSentinel, Log, TEXT("Mission CSV saved (%s): %s"), Reason, *Path);
	}
	else
	{
		UE_LOG(LogAeroSentinel, Error, TEXT("Could not close mission CSV: %s"), *Path);
	}
	File.Reset();
}

void FAeroMissionReport::WriteRow(const AAeroDronePawn& Drone, double SimulationSeconds, const TCHAR* Reason)
{
	const UWorld& World = *Drone.GetWorld();
	const auto* Clock = World.GetSubsystem<UAeroSimClockSubsystem>();
	const auto* Disasters = World.GetSubsystem<UAeroDisasterSubsystem>();
	const FVector Location = Drone.GetActorLocation();
	const FVector Velocity = Drone.CurrentVelocity;
	const FRotator Rotation = Drone.GetActorRotation();
	const auto* Battery = Drone.GetBattery();
	FCsvRow Row;
	Row.Integer(TEXT("mission_number"), Number);
	Row.Add(TEXT("mission_started_utc"), StartedUtc);
	Row.Add(TEXT("row_type"), Reason ? TEXT("finish") : TEXT("sample"));
	Row.Add(TEXT("end_reason"), Reason ? Reason : TEXT(""));
	Row.Add(TEXT("mission_second"), Reason ? FString() : LexToString(NextSecond));
	Row.Number(TEXT("mission_elapsed_s"), FMath::Max(0., SimulationSeconds - StartSim));
	Row.Number(TEXT("sim_seconds"), SimulationSeconds);
	Row.Add(TEXT("sim_utc"), Clock->GetSimulationUtcIso8601());
	Row.Add(TEXT("drone_id"), GetDefault<UAeroSimSettings>()->DroneId);
	Row.Add(TEXT("map"), UGameplayStatics::GetCurrentLevelName(&World));
	Row.Add(TEXT("scenario_run_id"), ScenarioRunId);
	Row.Add(TEXT("scenario_seed"), ScenarioSeed);
	FString RegionId, RegionName;
	AeroRecord::ResolveRegion(&World, Location, RegionId, RegionName);
	Row.Add(TEXT("region_id"), RegionId);
	Row.Add(TEXT("region_name"), RegionName);
	Row.Add(TEXT("drone_state"), StaticEnum<EAeroDroneState>()->GetNameStringByValue(static_cast<int64>(Drone.GetDroneState())));
	Row.Bool(TEXT("external_control"), Drone.IsExternalControlActive());
	Row.Number(TEXT("x_m"), Location.X / 100.);
	Row.Number(TEXT("y_m"), Location.Y / 100.);
	Row.Number(TEXT("z_m"), Location.Z / 100.);
	FGeographicCoordinates Geographic;
	if (const auto* Geo = World.GetSubsystem<UAeroGeoSubsystem>(); Geo && Geo->EngineToGeographic(Location, Geographic))
	{
		Row.Number(TEXT("latitude_deg"), Geographic.Latitude);
		Row.Number(TEXT("longitude_deg"), Geographic.Longitude);
		Row.Number(TEXT("wgs84_altitude_m"), Geographic.Altitude);
	}
	else
	{
		Row.Add(TEXT("latitude_deg"));
		Row.Add(TEXT("longitude_deg"));
		Row.Add(TEXT("wgs84_altitude_m"));
	}
	Row.Number(TEXT("pitch_deg"), Rotation.Pitch);
	Row.Number(TEXT("yaw_deg"), Rotation.Yaw);
	Row.Number(TEXT("roll_deg"), Rotation.Roll);
	const FVector Home = Drone.GetHomeLocation();
	Row.Number(TEXT("altitude_above_home_m"), (Location.Z - Home.Z) / 100.);
	Row.Number(TEXT("distance_from_home_m"), FVector::Dist2D(Location, Home) / 100.);
	Row.Number(TEXT("velocity_x_mps"), Velocity.X / 100.);
	Row.Number(TEXT("velocity_y_mps"), Velocity.Y / 100.);
	Row.Number(TEXT("velocity_z_mps"), Velocity.Z / 100.);
	Row.Number(TEXT("speed_mps"), Velocity.Size() / 100.);
	Row.Number(TEXT("distance_to_waypoint_m"), FVector::Dist(Location, Drone.GetActiveWaypoint()) / 100.);
	if (Battery)
	{
		Row.Number(TEXT("battery_pct"), Battery->GetStateOfChargeFraction() * 100.);
		Row.Number(TEXT("battery_wh"), Battery->RemainingWh);
	}
	else
	{
		Row.Add(TEXT("battery_pct"));
		Row.Add(TEXT("battery_wh"));
	}
	// A managed reset can install the next scenario before this mission writes its final row.
	if (Disasters && Disasters->GetScenarioRunId() == ScenarioRunId)
	{
		Disasters->GetGroundTruthAtLocation(Location, LastHazard);
	}
	const FAeroGroundTruth& Hazard = LastHazard;
	Row.Add(TEXT("hazard_type"), AeroDisasterNames::TypeToName(Hazard.DisasterType));
	Row.Add(TEXT("hazard_phase"), AeroDisasterNames::PhaseToName(Hazard.DisasterPhase));
	Row.Add(TEXT("hazard_instance_id"), Hazard.InstanceId);
	Row.Number(TEXT("hazard_severity"), Hazard.Severity);
	Row.Number(TEXT("hazard_radius_m"), Hazard.AffectedRadiusCm / 100.);
	Row.Number(TEXT("hazard_fire_intensity"), Hazard.FireIntensity);
	Row.Number(TEXT("hazard_water_depth_cm"), Hazard.WaterDepthCm);

	const auto Sensor = [&](const TCHAR* Prefix, const UAeroSensorComponent* Component)
	{
		const FString Name(Prefix);
		const auto* Baseline = SensorBaselines.Find(Component);
		const bool bEnabled = Component && Component->IsSensorEnabled();
		const int32 Captures = Baseline ? Component->SampleCount - Baseline->Key : 0;
		Row.Bool(Name + TEXT("_enabled"), bEnabled);
		Row.Integer(Name + TEXT("_samples"), Captures);
		Row.Integer(Name + TEXT("_skipped"), Baseline ? Component->SkippedCaptureCount - Baseline->Value : 0);
		if (bEnabled && Captures > 0)
		{
			Row.Number(Name + TEXT("_sample_age_s"), FMath::Max(0., SimulationSeconds - Component->LastSampleSimSeconds));
			return Component->GetLastMeasurement();
		}
		Row.Add(Name + TEXT("_sample_age_s"));
		return static_cast<const FJsonObject*>(nullptr);
	};

	const auto* Weather = Sensor(TEXT("weather"), Drone.GetWeatherSensor());
	Row.Measurement(Weather, TEXT("weather"), {
		TEXT("dropout"), TEXT("air_temperature_c_measured"), TEXT("air_temperature_c_ground_truth"),
		TEXT("wind_speed_mps_measured"), TEXT("wind_speed_mps_ground_truth"), TEXT("visibility_m_measured"),
		TEXT("visibility_m_ground_truth"), TEXT("precipitation_mm_per_hour_measured"), TEXT("precipitation_mm_per_hour_ground_truth"),
	});
	Row.Measurement(Sensor(TEXT("rainfall"), Drone.GetRainfallSensor()), TEXT("rainfall"), {
		TEXT("dropout"), TEXT("rainfall_mm_per_hour_measured"), TEXT("rainfall_mm_per_hour_ground_truth"),
	});
	Row.Measurement(Sensor(TEXT("soil"), Drone.GetSoilMoistureSensor()), TEXT("soil"), {
		TEXT("dropout"), TEXT("soil_moisture_fraction_measured"), TEXT("soil_moisture_fraction_ground_truth"),
		TEXT("surface_store"), TEXT("retained_water_mm"),
	});
	Row.Measurement(Sensor(TEXT("water"), Drone.GetWaterLevelSensor()), TEXT("water"), {
		TEXT("dropout"), TEXT("water_depth_cm_measured"), TEXT("water_depth_cm_ground_truth"), TEXT("confidence"),
	});
	Row.Measurement(Sensor(TEXT("gas"), Drone.GetGasSensor()), TEXT("gas"), {
		TEXT("dropout"), TEXT("co2_ppm_measured"), TEXT("co2_ppm_ground_truth"),
		TEXT("pm25_ug_per_m3_measured"), TEXT("pm25_ug_per_m3_ground_truth"),
	});
	Sensor(TEXT("rgb"), Drone.GetRgbCamera());
	Row.Measurement(Sensor(TEXT("thermal"), Drone.GetThermalCamera()), TEXT("thermal"), {
		TEXT("dropout"), TEXT("ambient_air_c_measured"), TEXT("ambient_air_c_ground_truth"),
	});

	FString Output;
	if (!bWroteHeader)
	{
		Output = FString::Join(Row.Columns, TEXT(",")) + TEXT("\r\n");
		bWroteHeader = true;
	}
	Output += FString::Join(Row.Cells, TEXT(",")) + TEXT("\r\n");
	FTCHARToUTF8 Utf8(*Output);
	File->Serialize(const_cast<ANSICHAR*>(Utf8.Get()), Utf8.Length());
	File->Flush();
	if (File->IsError())
	{
		UE_LOG(LogAeroSentinel, Error, TEXT("Could not write mission CSV row: %s"), *Path);
		File.Reset();
	}
}
