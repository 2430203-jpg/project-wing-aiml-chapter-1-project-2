"""D3 statistical anomaly detection using D2 image measurements."""
import hashlib
import math
from pathlib import Path


class ImageAnomalyDetector:

    HAZARD_MAPPING = {
        "fire": "fire",
        "smoke": "smoke",
        "landslide": "landslide",
        "structural_crack": "road_damage"
    }

    def __init__(self, model_dir):

        self.model_dir = Path(model_dir)
        self.models = {}

        self.load_models()

        # Identify the loaded D3 model collection
        self.version = self.get_model_version()

    # Load and validate hazard-specific Isolation Forest models
    def load_models(self):

        import joblib
        import sklearn

        for hazard, model_name in self.HAZARD_MAPPING.items():

            model_path = (
                self.model_dir
                / f"{model_name}_isolation_forest_local.joblib"
            )

            if not model_path.is_file():
                raise FileNotFoundError(
                    f"D3 model not found: {model_path}"
                )

            artifact = joblib.load(model_path)

            if artifact["sklearn_version"] != sklearn.__version__:
                raise ValueError(
                    f"Scikit-learn version mismatch for {hazard}"
                )

            if artifact["hazard_type"] != model_name:
                raise ValueError(
                    f"Incorrect model artifact for {hazard}"
                )

            expected_features = [
                "coverage_percentage",
                "detection_count",
                "region_count"
                if hazard == "structural_crack"
                else "mean_confidence"
            ]

            if artifact["feature_columns"] != expected_features:
                raise ValueError(
                    f"Incorrect feature columns for {hazard}"
                )

            model = artifact["model"]

            if list(model.feature_names_in_) != expected_features:
                raise ValueError(
                    f"Model feature mismatch for {hazard}"
                )

            self.models[hazard] = artifact

    # Convert D2 measurements into model-compatible features
    def prepare_features(self, hazard, measurements):

        import pandas as pd

        feature_columns = self.models[hazard]["feature_columns"]

        feature_values = []

        for feature in feature_columns:

            value = measurements[feature]

            # Match the original D3 training preprocessing
            if (
                feature == "mean_confidence"
                and value is None
                and measurements["detection_count"] == 0
            ):
                value = 0.0

            if value is None:
                raise ValueError(
                    f"Missing feature value: {hazard}/{feature}"
                )

            value = float(value)

            if not math.isfinite(value):
                raise ValueError(
                    f"Invalid feature value: {hazard}/{feature}"
                )

            # Validate image coverage percentage
            if feature == "coverage_percentage":

                if not 0.0 <= value <= 100.0:
                    raise ValueError(
                        f"Invalid coverage percentage: {value}"
                    )

            # Validate detection and region counts
            if feature in ["detection_count", "region_count"]:

                if value < 0 or not value.is_integer():
                    raise ValueError(
                        f"Invalid {feature}: {value}"
                    )

            # Validate mean detection confidence
            if feature == "mean_confidence":

                if not 0.0 <= value <= 1.0:
                    raise ValueError(
                        f"Invalid mean confidence: {value}"
                    )

            feature_values.append(value)

        # Validate consistency between measurement features
        validated_features = dict(
            zip(feature_columns, feature_values)
        )

        detection_count = validated_features["detection_count"]
        coverage = validated_features["coverage_percentage"]

        if detection_count == 0:

            if coverage != 0.0:
                raise ValueError(
                    "Positive coverage with zero detections"
                )

            if validated_features.get("mean_confidence", 0.0) != 0.0:
                raise ValueError(
                    "Positive confidence with zero detections"
                )

            if validated_features.get("region_count", 0) != 0:
                raise ValueError(
                    "Positive region count with zero detections"
                )

        # Validate consistency of road damage measurements
        if hazard == "structural_crack":

            region_count = validated_features["region_count"]

            if region_count == 0 and coverage > 0:
                raise ValueError(
                    "Positive road damage coverage with zero regions"
                )

            if region_count > 0 and coverage == 0:
                raise ValueError(
                    "Positive region count with zero coverage"
                )

        return pd.DataFrame(
            [feature_values],
            columns=feature_columns
        )

    # Generate a version identifier from the model files
    def get_model_version(self):

        combined_hash = hashlib.sha256()

        for model_name in sorted(self.HAZARD_MAPPING.values()):

            model_path = (
                self.model_dir
                / f"{model_name}_isolation_forest_local.joblib"
            )

            with model_path.open("rb") as model_file:

                model_hash = hashlib.file_digest(
                    model_file,
                    "sha256"
                ).hexdigest()

            combined_hash.update(model_name.encode())
            combined_hash.update(model_hash.encode())

        return f"isolation_forest:{combined_hash.hexdigest()[:16]}"
    # Perform statistical anomaly detection for one hazard
    def detect(self, hazard, measurements):

        if hazard not in self.models:
            raise ValueError(
                f"Unsupported hazard: {hazard}"
            )

        artifact = self.models[hazard]

        model = artifact["model"]

        features = self.prepare_features(
            hazard,
            measurements
        )

        prediction = int(model.predict(features)[0])

        anomaly_score = float(
            model.decision_function(features)[0]
        )

        return {
            "hazard_type": hazard,
            "method": "isolation_forest",
            "prediction": prediction,
            "is_anomaly": prediction == -1,
            "anomaly_score": anomaly_score
        }

    # Analyse all supported hazard measurements from an image
    def detect_all(self, measurements):

        results = {}

        for hazard, features in measurements.items():

            if hazard not in self.models:
                continue

            results[hazard] = self.detect(
                hazard,
                features
            )

        return results