"""D3 temporal anomaly detection using historical image measurements."""

import math

import numpy as np


class ImageTemporalDetector:

    def __init__(
        self,
        baseline_size=10,
        z_threshold=3.0,
        cusum_drift=0.5,
        cusum_threshold=5.0
    ):

        if baseline_size < 3:
            raise ValueError("baseline_size must be at least 3")

        parameters = [
            z_threshold,
            cusum_drift,
            cusum_threshold
        ]

        if any(
            not math.isfinite(value) or value <= 0
            for value in parameters
        ):
            raise ValueError("Thresholds must be finite and positive")

        self.baseline_size = baseline_size
        self.z_threshold = z_threshold
        self.cusum_drift = cusum_drift
        self.cusum_threshold = cusum_threshold

    # Validate historical image measurements
    def prepare_series(self, records):

        ordered_records = sorted(
            records,
            key=lambda record: record["timestamp"]
        )

        timestamps = []
        coverage_values = []

        for record in ordered_records:

            timestamp = record["timestamp"]

            coverage = float(
                record["features"]["coverage_percentage"]
            )

            if not math.isfinite(coverage):
                raise ValueError("Non-finite coverage value")

            if not 0.0 <= coverage <= 100.0:
                raise ValueError("Invalid coverage percentage")

            if timestamps and timestamp == timestamps[-1]:
                raise ValueError("Duplicate measurement timestamp")

            timestamps.append(timestamp)
            coverage_values.append(coverage)

        return timestamps, np.asarray(
            coverage_values,
            dtype=float
        )

    # Calculate Z-score anomalies against a fixed baseline
    def detect_zscore(self, records):

        timestamps, values = self.prepare_series(records)

        if len(values) <= self.baseline_size:
            return []

        baseline = values[:self.baseline_size]

        baseline_mean = float(np.mean(baseline))
        baseline_std = float(np.std(baseline))

        if baseline_std <= 1e-9:
            return []

        events = []

        for index in range(self.baseline_size, len(values)):

            current_value = float(values[index])

            z_score = (
                current_value - baseline_mean
            ) / baseline_std

            if abs(z_score) >= self.z_threshold:

                events.append({
                    "timestamp": timestamps[index],
                    "method": "zscore",
                    "coverage_percentage": current_value,
                    "baseline_mean": baseline_mean,
                    "baseline_std": baseline_std,
                    "score": float(z_score),
                    "direction": (
                        "increasing" if z_score > 0
                        else "decreasing"
                    )
                })

        return events

    # Detect sustained upward and downward changes
    def detect_cusum(self, records):

        timestamps, values = self.prepare_series(records)

        if len(values) <= self.baseline_size:
            return []

        baseline = values[:self.baseline_size]

        baseline_mean = float(np.mean(baseline))
        baseline_std = float(np.std(baseline, ddof=1))

        if baseline_std <= 1e-9:
            return []

        positive_sum = 0.0
        negative_sum = 0.0

        events = []

        for index in range(self.baseline_size, len(values)):

            current_value = float(values[index])

            standardized_value = (
                current_value - baseline_mean
            ) / baseline_std

            positive_sum = max(
                0.0,
                positive_sum
                + standardized_value
                - self.cusum_drift
            )

            negative_sum = max(
                0.0,
                negative_sum
                - standardized_value
                - self.cusum_drift
            )

            if positive_sum >= self.cusum_threshold:

                events.append({
                    "timestamp": timestamps[index],
                    "method": "cusum",
                    "coverage_percentage": current_value,
                    "baseline_mean": baseline_mean,
                    "baseline_std": baseline_std,
                    "score": float(positive_sum),
                    "direction": "increasing"
                })

                positive_sum = 0.0

            if negative_sum >= self.cusum_threshold:

                events.append({
                    "timestamp": timestamps[index],
                    "method": "cusum",
                    "coverage_percentage": current_value,
                    "baseline_mean": baseline_mean,
                    "baseline_std": baseline_std,
                    "score": float(negative_sum),
                    "direction": "decreasing"
                })

                negative_sum = 0.0

        return events

    # Detect significant changes between consecutive measurement windows
    def detect_change_points(
        self,
        records,
        window_size=10,
        p_threshold=0.01,
        min_change=5.0
    ):

        from scipy.stats import ttest_ind

        if window_size < 3:
            raise ValueError("window_size must be at least 3")

        if not 0 < p_threshold < 1:
            raise ValueError("Invalid p-value threshold")

        if not math.isfinite(min_change) or min_change <= 0:
            raise ValueError("Invalid minimum change")

        timestamps, values = self.prepare_series(records)

        if len(values) < 2 * window_size:
            return []

        events = []

        for index in range(
            window_size,
            len(values) - window_size + 1
        ):

            before = values[index - window_size:index]
            after = values[index:index + window_size]

            before_mean = float(np.mean(before))
            after_mean = float(np.mean(after))

            change = after_mean - before_mean

            if abs(change) < min_change:
                continue

            # Handle constant measurement windows
            if np.std(before) <= 1e-9 and np.std(after) <= 1e-9:

                p_value = 0.0

            else:

                _, p_value = ttest_ind(
                    before,
                    after,
                    equal_var=False
                )

                p_value = float(p_value)

            if not math.isfinite(p_value):
                continue

            if p_value < p_threshold:

                events.append({
                    "timestamp": timestamps[index],
                    "confirmed_at": timestamps[index + window_size - 1],
                    "method": "change_point",
                    "before_mean": before_mean,
                    "after_mean": after_mean,
                    "change_percentage_points": change,
                    "p_value": p_value,
                    "direction": (
                        "increasing" if change > 0
                        else "decreasing"
                    )
                })

        return events

    # Analyse long-term changes in image coverage
    def analyse_trend(
        self,
        records,
        min_samples=10,
        p_threshold=0.05,
        min_slope=0.1
    ):

        from scipy.stats import linregress

        if min_samples < 3:
            raise ValueError("min_samples must be at least 3")

        if not 0 < p_threshold < 1:
            raise ValueError("Invalid p-value threshold")

        if not math.isfinite(min_slope) or min_slope <= 0:
            raise ValueError("Invalid minimum slope")

        timestamps, values = self.prepare_series(records)

        if len(values) < min_samples:
            return None

        # Convert timestamps into elapsed days
        elapsed_days = np.asarray([
            (timestamp - timestamps[0]).total_seconds() / 86400
            for timestamp in timestamps
        ])

        duration_days = float(elapsed_days[-1])

        if duration_days <= 0:
            return None

        # Handle constant measurement sequences
        if np.std(values) <= 1e-9:

            slope = 0.0
            p_value = 1.0
            r_squared = 0.0

        else:

            regression = linregress(
                elapsed_days,
                values
            )

            slope = float(regression.slope)
            p_value = float(regression.pvalue)
            r_squared = float(regression.rvalue ** 2)

        significant = (
            p_value < p_threshold
            and abs(slope) >= min_slope
        )

        if significant:

            direction = (
                "increasing" if slope > 0
                else "decreasing"
            )

        else:

            direction = "stable"

        return {
            "method": "linear_regression",
            "start_timestamp": timestamps[0],
            "end_timestamp": timestamps[-1],
            "sample_count": len(values),
            "duration_days": duration_days,
            "slope_percentage_points_per_day": slope,
            "p_value": p_value,
            "r_squared": r_squared,
            "significant": significant,
            "direction": direction,
            "initial_coverage": float(values[0]),
            "latest_coverage": float(values[-1]),
            "total_change_percentage_points": float(
                values[-1] - values[0]
            )
        }

    # Run all temporal analysis algorithms
    def analyse_all(self, records):

        return {
            "sample_count": len(records),
            "zscore_events": self.detect_zscore(records),
            "cusum_events": self.detect_cusum(records),
            "change_point_events": self.detect_change_points(records),
            "trend": self.analyse_trend(records)
        }