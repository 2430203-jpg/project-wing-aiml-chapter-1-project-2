// Copyright AeroSentinel. All Rights Reserved.
#pragma once

#include "CoreMinimal.h"
#include "Core/AeroTypes.h"

class AAeroDronePawn;
class FArchive;
class UAeroSensorComponent;

/** Tabular telemetry for one Unreal mission, written on the game thread. */
class FAeroMissionReport
{
public:
	~FAeroMissionReport();
	static TSharedPtr<FAeroMissionReport> Start(const AAeroDronePawn& Drone);
	void Sample(const AAeroDronePawn& Drone, double SimulationSeconds);
	void Finish(const AAeroDronePawn& Drone, const TCHAR* Reason);

private:
	void WriteRow(const AAeroDronePawn& Drone, double SimulationSeconds, const TCHAR* Reason);
	TUniquePtr<FArchive> File;
	FString Path;
	FString StartedUtc;
	FString ScenarioRunId;
	FString ScenarioSeed;
	FAeroGroundTruth LastHazard;
	int64 Number = 0;
	double StartSim = 0;
	int64 NextSecond = 0;
	bool bWroteHeader = false;
	TMap<const UAeroSensorComponent*, TPair<int32, int32>> SensorBaselines;
};
