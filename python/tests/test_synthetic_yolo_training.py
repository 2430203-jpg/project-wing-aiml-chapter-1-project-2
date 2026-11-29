import pytest

from scripts.train_synthetic_yolo import CLASS_NAMES, generate_yolo_dataset


def test_synthetic_yolo_dataset_has_reproducible_valid_boxes(tmp_path):
    pytest.importorskip("cv2")
    first = tmp_path / "first"
    second = tmp_path / "second"

    counts = generate_yolo_dataset(
        first,
        train_per_class=1,
        validation_per_class=1,
        image_size=128,
        seed=17,
    )
    generate_yolo_dataset(
        second,
        train_per_class=1,
        validation_per_class=1,
        image_size=128,
        seed=17,
    )

    assert counts == {"train": len(CLASS_NAMES), "val": len(CLASS_NAMES)}
    for split in ("train", "val"):
        for class_index, _ in enumerate(CLASS_NAMES):
            stem = f"{class_index:02d}-00000"
            label = (first / "labels" / split / f"{stem}.txt").read_text(encoding="utf-8")
            duplicate = (second / "labels" / split / f"{stem}.txt").read_text(encoding="utf-8")
            assert label == duplicate
            class_id, *box = (float(value) for value in label.split())
            assert class_id == class_index
            assert len(box) == 4
            assert all(0.0 < value <= 1.0 for value in box)
            assert (first / "images" / split / f"{stem}.jpg").read_bytes() == (
                second / "images" / split / f"{stem}.jpg"
            ).read_bytes()

    dataset_yaml = (first / "data.yaml").read_text(encoding="utf-8")
    assert "train: images/train" in dataset_yaml
    assert "val: images/val" in dataset_yaml
    for class_name in CLASS_NAMES:
        assert class_name in dataset_yaml
