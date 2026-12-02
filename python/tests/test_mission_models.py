from __future__ import annotations

from pathlib import Path

from aerosentinel.intelligence.mission_models import StoredImageDetector
from aerosentinel.intelligence.unreal_dataset import FEATURE_NAMES, FeatureHistory
from aerosentinel.storage.image_store import LocalImageStore
from aerosentinel_schemas import GeoPoint, Observation, SensorType, utcnow


def test_causal_feature_masks_distinguish_measured_zero_from_unavailable():
    history = FeatureHistory(5)
    values = [None] * len(FEATURE_NAMES)
    depth = FEATURE_NAMES.index("water_depth_m")
    values[depth] = 0.0
    first = history.row(10, values)
    fresh = history.row(15, [None] * len(FEATURE_NAMES))
    stale = history.row(16, [None] * len(FEATURE_NAMES))
    assert first[depth] == fresh[depth] == stale[depth] == 0
    assert first[len(FEATURE_NAMES) + depth] == fresh[len(FEATURE_NAMES) + depth] == 1
    assert stale[len(FEATURE_NAMES) + depth] == 0


def test_image_adapter_resolves_only_uploaded_rgb(tmp_path):
    frames = LocalImageStore(tmp_path / "media")
    content = b"\x89PNG\r\n\x1a\nmock"
    frames.put("recorded.png", content, "image/png")
    received = []

    class Detector:
        def detect(self, observation):
            path = Path(observation.image_uri)
            assert path.read_bytes() == content
            received.append(path)
            return []

    adapter = StoredImageDetector(Detector(), frames)
    observation = Observation(region_id="r", zone_id="r/z", patrol_id="p", sensor=SensorType.RGB,
                              timestamp=utcnow(), position=GeoPoint(lat=1, lon=2), image_uri="/media/recorded.png")
    adapter.detect(observation.model_copy(update={"image_uri": "https://example.invalid/remote.png"}))
    adapter.detect(observation.model_copy(update={"sensor": SensorType.THERMAL}))
    assert received == []
    adapter.detect(observation)
    assert len(received) == 1 and not received[0].exists()
