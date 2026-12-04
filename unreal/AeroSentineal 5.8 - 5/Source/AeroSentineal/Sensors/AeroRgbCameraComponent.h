// Copyright AeroSentinel. All Rights Reserved.

#pragma once

#include "CoreMinimal.h"
#include "Sensors/AeroSensorComponent.h"
#include "AeroRgbCameraComponent.generated.h"

class USceneCaptureComponent2D;
class UTextureRenderTarget2D;
class FImageWriteTask;

/**
 * The visible-light camera.
 *
 * Renders through a SceneCapture2D into a render target and writes each sample to
 * <DatasetRoot>/RGB/<DroneId>/ as a PNG named after the simulated UTC timestamp, so a frame on disk
 * can be matched to a telemetry row without reading any index.
 *
 * CaptureScene() is called synchronously on the clock tick: at simulation time T the image must be
 * the image of frame T, and a deferred capture would land on a later frame once the airframe has
 * already moved.
 *
 * Pixel readback runs on the render thread. ImageWriteQueue encodes the PNG and publishes its
 * annotation after the image is complete. At most two exports per camera may be in flight.
 */
UCLASS(ClassGroup = (Aero), meta = (BlueprintSpawnableComponent))
class AEROSENTINEAL_API UAeroRgbCameraComponent : public UAeroSensorComponent
{
	GENERATED_BODY()

public:
	UAeroRgbCameraComponent();

	virtual void BeginPlay() override;

	UPROPERTY(VisibleAnywhere, BlueprintReadOnly, Category = "Aero|Sensor")
	TObjectPtr<USceneCaptureComponent2D> SceneCapture;

	UPROPERTY(BlueprintReadOnly, Category = "Aero|Sensor")
	TObjectPtr<UTextureRenderTarget2D> RenderTarget;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Aero|Sensor", meta = (ClampMin = "64", ClampMax = "4096"))
	int32 ResolutionX = 640;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Aero|Sensor", meta = (ClampMin = "64", ClampMax = "4096"))
	int32 ResolutionY = 480;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Aero|Sensor", meta = (ClampMin = "10.0", ClampMax = "170.0"))
	float FOVAngle = 60.0f;

	/** Write each captured frame to disk. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Aero|Sensor")
	bool bWriteFramesToDisk = true;

	/**
	 * Write a JSON annotation beside each frame: pose in both world and WGS84 space, camera intrinsics,
	 * sim timestamp and drone context.
	 */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Aero|Sensor")
	bool bWriteAnnotations = true;

	/**
	 * Write a YOLO label file beside each frame: one row per hazard visible in that view, using the class
	 * indices the run manifest declares. An empty file is a verified negative, not a lost label.
	 */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Aero|Sensor")
	bool bWriteYoloLabels = true;

	UFUNCTION(BlueprintPure, Category = "Aero|Sensor")
	UTextureRenderTarget2D* GetRenderTarget() const { return RenderTarget; }

protected:
	virtual void CaptureSample(double SimulationSeconds) override;

	/** Configure the image worker using settings copied at capture time. */
	virtual void ConfigureFrame(FImageWriteTask& Image) const;

	/** Subclasses add their own measurement block to the frame record. */
	virtual void AddSensorFields(TSharedRef<class FJsonObject> Root, double SimulationSeconds) const {}

	/**
	 * Project every live hazard into this camera's image plane and attach the result to the record.
	 *
	 * Returns the YOLO body of the label file. Runs synchronously at capture time, against the same
	 * instant the frame is rendered, so a box can never describe a later pose than its image: the
	 * capture context travels inside the record instead of being re-read when the readback lands.
	 */
	FString BuildImageAnnotations(TSharedRef<class FJsonObject> Record, const FString& LabelPath) const;

	/** Pinhole projection of a world point to normalised image space. False when outside the frame. */
	bool ProjectToImage(const FVector& WorldPoint, FVector2D& OutNormalised) const;

private:
	TArray<TWeakPtr<FImageWriteTask>> PendingImages;
};
