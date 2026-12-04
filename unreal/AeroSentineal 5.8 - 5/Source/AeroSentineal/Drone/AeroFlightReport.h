#pragma once

#include "CoreMinimal.h"
#include "Engine/EngineBaseTypes.h"

/** One takeoff-to-landing interval. Image workers retain their original flight across landing. */
class FAeroFlightReport : public TSharedFromThis<FAeroFlightReport>
{
public:
	static TSharedRef<FAeroFlightReport> Start(UWorld& World, const FString& DroneName);
	void Finish(const TCHAR* Reason);
	void PrintSnapshot(FOutputDevice& Out);
	void CountSample(const FString& Sensor);
	void SkipCamera(const FString& Sensor, const TCHAR* Reason, int32 Count = 1);
	void QueueCamera(const FString& Sensor);
	void CompleteCamera(const FString& Sensor, bool bSaved);

private:
	void Frame(UWorld* TickedWorld, ELevelTick TickType, float Delta);
	FString WriteLocked(FOutputDevice* Out = nullptr);
	UWorld* FlightWorld = nullptr;
	FDelegateHandle FrameHandle;
	FString FlightId, Drone, Directory, StartedUtc, EndReason;
	double StartSim = 0, EndSim = 0, LastFrame = 0;
	TArray<float> FrameMs;
	FCriticalSection Mutex;
	struct FCameraCounts
	{
		int32 Requested = 0, Saved = 0, Failed = 0, Pending = 0;
		TMap<FString, int32> Skipped;
	};
	TMap<FString, FCameraCounts> Cameras;
	TMap<FString, int32> Samples;
};
