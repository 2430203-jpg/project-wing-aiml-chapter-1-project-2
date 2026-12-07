"""D2: severity quantification."""
from __future__ import annotations

import math

from aerosentinel_schemas import Detection, HazardType, Measurement, Observation


def measure(det: Detection, obs: Observation) -> Measurement | None:
    specs = {
        HazardType.FLOOD: (("water_level_m", "water_depth_m"), "water_depth", "m", 0.05, False),
        HazardType.FIRE: (("affected_area_m2", "fire_area_m2", "burn_area_m2"),
                          "burn_area", "m2", 0.15, True),
        HazardType.LANDSLIDE: (("affected_area_m2", "landslide_area_m2"),
                               "affected_area", "m2", 0.20, True),
        HazardType.STRUCTURAL_CRACK: (("crack_length_mm", "crack_width_mm"),
                                      "crack_extent", "mm", 0.10, True),
        HazardType.SMOKE: (("smoke_density",), "smoke_density", "ppm", 0.10, True),
    }
    keys, metric, unit, uncertainty, must_be_positive = specs[det.hazard]
    value = next(
        (
            obs.readings[key]
            for key in keys
            if key in obs.readings
            and math.isfinite(obs.readings[key])
            and (obs.readings[key] > 0 if must_be_positive else obs.readings[key] >= 0)
        ),
        None,
    )
    if value is None:
        return None
    return Measurement(
        detection_id=det.id,
        metric=metric,
        value=value,
        unit=unit,
        uncertainty=uncertainty,
    )

# Convert normalized YOLO bounding boxes into pixel coordinates
def bbox_to_pixels(bbox, image_width, image_height):
    x_center, y_center, width, height = bbox

    x1 = math.floor((x_center - width / 2) * image_width)
    y1 = math.floor((y_center - height / 2) * image_height)

    x2 = math.ceil((x_center + width / 2) * image_width)
    y2 = math.ceil((y_center + height / 2) * image_height)

    x1 = max(0, min(x1, image_width))
    y1 = max(0, min(y1, image_height))
    x2 = max(0, min(x2, image_width))
    y2 = max(0, min(y2, image_height))

    return x1, y1, x2, y2
# Calculate the combined coverage of bounding boxes without overlapping areas
def calculate_bbox_coverage(detections, image_width, image_height):
    import numpy as np

    coverage_mask = np.zeros(
        (image_height, image_width),
        dtype=np.uint8
    )

    for detection in detections:
        if detection.bbox_xywh is None:
            continue

        x1, y1, x2, y2 = bbox_to_pixels(
            detection.bbox_xywh,
            image_width,
            image_height
        )

        if x2 > x1 and y2 > y1:
            coverage_mask[y1:y2, x1:x2] = 1

    total_area_pixels = int(np.count_nonzero(coverage_mask))
    image_area = image_width * image_height

    coverage_percentage = (total_area_pixels / image_area) * 100

    return total_area_pixels, coverage_percentage
# Calculate road damage coverage within detected bounding boxes
def calculate_road_damage_coverage(image, detections):
    import cv2
    import numpy as np

    height, width = image.shape[:2]

    road_damage_mask = np.zeros(
        (height, width),
        dtype=np.uint8
    )

    detection_count = 0
    region_count = 0
    min_region_area = 20

    for detection in detections:

        if detection.hazard != HazardType.STRUCTURAL_CRACK:
            continue

        if detection.bbox_xywh is None:
            continue

        x1, y1, x2, y2 = bbox_to_pixels(
            detection.bbox_xywh,
            width,
            height
        )

        if x2 <= x1 or y2 <= y1:
            continue

        detection_count += 1

        # Extract detected road region
        roi = image[y1:y2, x1:x2]

        if roi.size == 0:
            continue

        gray_roi = cv2.cvtColor(
            roi,
            cv2.COLOR_BGR2GRAY
        )

        # Improve local contrast
        clahe = cv2.createCLAHE(
            clipLimit=2.0,
            tileGridSize=(8, 8)
        )

        enhanced_roi = clahe.apply(gray_roi)

        # Reduce image noise
        blurred_roi = cv2.GaussianBlur(
            enhanced_roi,
            (5, 5),
            0
        )

        # Extract dark road damage regions
        threshold_roi = cv2.adaptiveThreshold(
            blurred_roi,
            255,
            cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
            cv2.THRESH_BINARY_INV,
            31,
            10
        )

        # Remove noise and clean extracted regions
        kernel = cv2.getStructuringElement(
            cv2.MORPH_ELLIPSE,
            (3, 3)
        )

        opened_roi = cv2.morphologyEx(
            threshold_roi,
            cv2.MORPH_OPEN,
            kernel
        )

        cleaned_roi = cv2.morphologyEx(
            opened_roi,
            cv2.MORPH_CLOSE,
            kernel
        )

        # Identify connected damage regions
        number_of_labels, labels, stats, _ = (
            cv2.connectedComponentsWithStats(
                cleaned_roi,
                connectivity=8
            )
        )

        roi_mask = road_damage_mask[y1:y2, x1:x2]

        for region_id in range(1, number_of_labels):

            region_area = stats[
                region_id,
                cv2.CC_STAT_AREA
            ]

            if region_area < min_region_area:
                continue

            component_mask = labels == region_id

            roi_mask[component_mask] = 1

            region_count += 1

    # Calculate total extracted road damage area
    total_area_pixels = int(
        np.count_nonzero(road_damage_mask)
    )

    image_area_pixels = width * height

    coverage_percentage = (
        total_area_pixels / image_area_pixels
    ) * 100

    return {
        "detection_count": detection_count,
        "region_count": region_count,
        "total_area_pixels": total_area_pixels,
        "coverage_percentage": coverage_percentage
    }
# Generate hazard-wise measurements for a single image
def measure_image_hazards(image, detections):

    height, width = image.shape[:2]

    supported_hazards = [
        HazardType.FIRE,
        HazardType.SMOKE,
        HazardType.LANDSLIDE,
        HazardType.STRUCTURAL_CRACK
    ]

    measurements = {}

    for hazard in supported_hazards:

        hazard_detections = [
            detection for detection in detections
            if detection.hazard == hazard
            and detection.bbox_xywh is not None
        ]

        if not hazard_detections:
            continue

        # Apply road damage ROI measurement
        if hazard == HazardType.STRUCTURAL_CRACK:

            results = calculate_road_damage_coverage(
                image,
                hazard_detections
            )

        # Apply bounding box union measurement
        else:

            area, coverage = calculate_bbox_coverage(
                hazard_detections,
                width,
                height
            )

            confidence_scores = [
                detection.confidence
                for detection in hazard_detections
            ]

            results = {
                "detection_count": len(hazard_detections),
                "confidence_scores": confidence_scores,
                "mean_confidence": (
                    sum(confidence_scores) / len(confidence_scores)
                ),
                "total_area_pixels": area,
                "coverage_percentage": coverage
            }

        measurements[hazard.value] = results

    return measurements
# Load images from local paths or backend image storage
def load_observation_image(obs, images=None):
    import cv2
    import numpy as np

    if not obs.image_uri:
        return None

    image_uri = obs.image_uri

    # Retrieve stored camera frames
    if image_uri.startswith("/media/"):

        if images is None:
            raise ValueError("ImageStore is required for stored images")

        image_key = image_uri.removeprefix("/media/")

        content, _ = images.get(image_key)

        image_array = np.frombuffer(
            content,
            dtype=np.uint8
        )

        image = cv2.imdecode(
            image_array,
            cv2.IMREAD_COLOR
        )

    # Load local images for testing
    else:
        image = cv2.imread(image_uri)

    if image is None:
        raise ValueError("Unable to decode observation image")

    return image