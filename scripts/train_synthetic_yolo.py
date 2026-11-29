"""Generate synthetic box labels and train a non-deployable YOLO smoke test model."""
from __future__ import annotations

import argparse
import json
import random
import shutil
import tempfile
from pathlib import Path
from typing import Any

CLASS_NAMES = ("flood", "fire", "smoke", "landslide", "crack")


def _draw_scene(
    cv2: Any,
    np: Any,
    rng: random.Random,
    size: int,
    class_index: int,
) -> tuple[Any, tuple[int, int, int, int]]:
    image = np.zeros((size, size, 3), dtype=np.uint8)
    base = (rng.randint(35, 85), rng.randint(55, 120), rng.randint(25, 70))
    gradient = rng.randint(10, 50)
    for row in range(size):
        shade = max(0, min(255, base[0] + int(row / size * gradient)))
        image[row, :] = (shade, base[1], base[2])
    noise = np.random.default_rng(rng.randrange(2**32)).normal(0, 7, (size, size, 1))
    image = np.clip(image.astype(np.float32) + noise, 0, 255).astype(np.uint8)
    cv2.line(image, (0, size // 2), (size - 1, size // 2), (90, 90, 90), 2)

    width = rng.randint(size // 4, size // 2)
    height = rng.randint(size // 5, size // 3)
    center_x = rng.randint(width // 2 + 4, size - width // 2 - 4)
    center_y = rng.randint(height // 2 + 4, size - height // 2 - 4)
    x1, y1 = center_x - width // 2, center_y - height // 2
    x2, y2 = x1 + width, y1 + height

    if class_index == 0:
        points = np.array([
            (x1, center_y),
            (x1 + width // 4, y1),
            (center_x, y1 + height // 4),
            (x2, center_y),
            (center_x + width // 4, y2),
            (x1 + width // 5, y2),
        ], dtype=np.int32)
        cv2.fillPoly(image, [points], (185, 90, 35))
        for offset in range(3):
            y = y1 + (offset + 1) * height // 4
            cv2.line(image, (x1 + 4, y), (x2 - 4, y + rng.randint(-3, 3)), (220, 160, 95), 2)
    elif class_index == 1:
        for _ in range(4):
            smoke_x = center_x + rng.randint(-width // 5, width // 5)
            smoke_y = y1 + height // 5 + rng.randint(0, height // 5)
            cv2.ellipse(
                image,
                (smoke_x, smoke_y),
                (max(2, width // 8), max(2, height // 8)),
                0,
                0,
                360,
                (75, 75, 75),
                -1,
            )
        for _ in range(5):
            flame_x = center_x + rng.randint(-width // 6, width // 6)
            flame_y = center_y + rng.randint(-height // 8, height // 8)
            cv2.ellipse(
                image,
                (flame_x, flame_y),
                (max(3, width // 12), max(3, height // 6)),
                0,
                0,
                360,
                (20, 100 + rng.randrange(100), 235),
                -1,
            )
    elif class_index == 2:
        overlay = image.copy()
        for _ in range(8):
            cloud_x = center_x + rng.randint(-width // 5, width // 5)
            cloud_y = center_y + rng.randint(-height // 5, height // 5)
            cloud_width = rng.randint(max(3, width // 10), max(4, width // 6))
            cloud_height = rng.randint(max(3, height // 10), max(4, height // 6))
            cv2.ellipse(
                overlay,
                (cloud_x, cloud_y),
                (cloud_width, cloud_height),
                0,
                0,
                360,
                (145, 145, 145),
                -1,
            )
        image = cv2.addWeighted(overlay, 0.72, image, 0.28, 0)
    elif class_index == 3:
        points = np.array([
            (x1, y2),
            (x1 + width // 5, center_y),
            (center_x - width // 8, y1),
            (center_x + width // 5, center_y),
            (x2, y1 + height // 3),
            (x2 - width // 8, y2),
        ], dtype=np.int32)
        cv2.fillPoly(image, [points], (55, 85, 125))
        for _ in range(12):
            radius = rng.randint(2, 5)
            rock_x = rng.randint(x1 + radius, x2 - radius)
            rock_y = rng.randint(y1 + radius, y2 - radius)
            cv2.circle(image, (rock_x, rock_y), radius, (45, 70, 105), -1)
    else:
        cv2.rectangle(
            image,
            (0, center_y - height // 4),
            (size - 1, center_y + height // 4),
            (75, 75, 75),
            -1,
        )
        points = np.array([
            (x1, center_y),
            (x1 + width // 5, center_y - rng.randint(3, 12)),
            (center_x, center_y + rng.randint(2, 10)),
            (center_x + width // 5, center_y - rng.randint(2, 10)),
            (x2, center_y + rng.randint(-4, 4)),
        ], dtype=np.int32)
        cv2.polylines(
            image,
            [points],
            False,
            (15, 15, 15),
            thickness=max(2, size // 100),
        )

    return image, (x1, y1, x2, y2)


def generate_yolo_dataset(
    root: str | Path,
    *,
    train_per_class: int = 120,
    validation_per_class: int = 40,
    image_size: int = 256,
    seed: int = 42,
) -> dict[str, int]:
    """Write a reproducible synthetic dataset with exact generated bounding boxes."""
    if train_per_class < 1 or validation_per_class < 1 or image_size < 128:
        raise ValueError("sample counts must be positive and image_size must be at least 128")
    try:
        import cv2
        import numpy as np
    except ImportError as exc:
        raise RuntimeError("Synthetic YOLO data generation requires the project 'ml' extra") from exc

    root_path = Path(root)
    counts = {"train": 0, "val": 0}
    for split, samples_per_class, split_seed in (
        ("train", train_per_class, seed),
        ("val", validation_per_class, seed + 1_000_003),
    ):
        rng = random.Random(split_seed)
        for class_index, _ in enumerate(CLASS_NAMES):
            for sample_index in range(samples_per_class):
                image, (x1, y1, x2, y2) = _draw_scene(cv2, np, rng, image_size, class_index)
                stem = f"{class_index:02d}-{sample_index:05d}"
                image_dir = root_path / "images" / split
                label_dir = root_path / "labels" / split
                image_dir.mkdir(parents=True, exist_ok=True)
                label_dir.mkdir(parents=True, exist_ok=True)
                image_path = image_dir / f"{stem}.jpg"
                if not cv2.imwrite(str(image_path), image, [cv2.IMWRITE_JPEG_QUALITY, 92]):
                    raise OSError(f"Unable to write synthetic image {image_path}")
                box_width = (x2 - x1) / image_size
                box_height = (y2 - y1) / image_size
                center_x = (x1 + x2) / (2 * image_size)
                center_y = (y1 + y2) / (2 * image_size)
                (label_dir / f"{stem}.txt").write_text(
                    f"{class_index} {center_x:.6f} {center_y:.6f} {box_width:.6f} {box_height:.6f}\n",
                    encoding="utf-8",
                )
                counts[split] += 1

    names = json.dumps(list(CLASS_NAMES))
    yaml = (
        f"path: {root_path.resolve().as_posix()}\n"
        "train: images/train\n"
        "val: images/val\n"
        f"names: {names}\n"
    )
    (root_path / "data.yaml").write_text(yaml, encoding="utf-8")
    return counts


def train_synthetic_model(
    *,
    output: str | Path = "models/aerosentinel-yolo-synthetic.pt",
    train_per_class: int = 120,
    validation_per_class: int = 40,
    image_size: int = 256,
    epochs: int = 20,
    batch_size: int = 16,
    seed: int = 42,
    device: str = "cpu",
) -> dict[str, Any]:
    """Train from random initialization, then evaluate on independently generated scenes."""
    if epochs < 1 or batch_size < 1:
        raise ValueError("epochs and batch_size must be positive")
    try:
        from ultralytics import YOLO
    except ImportError as exc:
        raise RuntimeError(
            'Install a Python/PyTorch-compatible environment with `pip install -e "python[ml]"`.'
        ) from exc

    output_path = Path(output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="aerosentinel-yolo-") as temporary:
        work_root = Path(temporary)
        dataset_root = work_root / "dataset"
        counts = generate_yolo_dataset(
            dataset_root,
            train_per_class=train_per_class,
            validation_per_class=validation_per_class,
            image_size=image_size,
            seed=seed,
        )
        run_root = work_root / "training"
        model = YOLO("yolov8n.yaml")
        model.train(
            data=str(dataset_root / "data.yaml"),
            epochs=epochs,
            imgsz=image_size,
            batch=batch_size,
            workers=0,
            device=device,
            project=str(run_root),
            name="synthetic",
            exist_ok=True,
            seed=seed,
            deterministic=True,
            pretrained=False,
            cache=False,
            plots=False,
            verbose=False,
        )
        best_path = run_root / "synthetic" / "weights" / "best.pt"
        if not best_path.is_file():
            raise RuntimeError(f"YOLO training did not create its best checkpoint at {best_path}")
        validator = YOLO(str(best_path))
        validation = validator.val(
            data=str(dataset_root / "data.yaml"),
            split="val",
            imgsz=image_size,
            batch=batch_size,
            workers=0,
            device=device,
            plots=False,
            verbose=False,
        )
        metric_values = {}
        for key, value in validation.results_dict.items():
            if isinstance(value, (int, float)) or hasattr(value, "item"):
                metric_values[key] = float(value.item() if hasattr(value, "item") else value)
        shutil.copy2(best_path, output_path)

    metadata = {
        "artifact_format": "aerosentinel-yolo-synthetic/1",
        "training_dataset": "generated geometric hazard scenes; not Unreal or field imagery",
        "validation_scope": "independently generated synthetic validation scenes",
        "deployable": False,
        "class_names": list(CLASS_NAMES),
        "train_images": counts["train"],
        "validation_images": counts["val"],
        "image_size": image_size,
        "epochs": epochs,
        "seed": seed,
        "weights": str(output_path),
        "validation_metrics": metric_values,
    }
    metrics_path = output_path.with_name(output_path.stem + ".metrics.json")
    metrics_path.write_text(json.dumps(metadata, indent=2, allow_nan=False), encoding="utf-8")
    return metadata


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default="models/aerosentinel-yolo-synthetic.pt")
    parser.add_argument("--train-per-class", type=int, default=120)
    parser.add_argument("--validation-per-class", type=int, default=40)
    parser.add_argument("--image-size", type=int, default=256)
    parser.add_argument("--epochs", type=int, default=20)
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--device", default="cpu")
    args = parser.parse_args()
    try:
        result = train_synthetic_model(
            output=args.output,
            train_per_class=args.train_per_class,
            validation_per_class=args.validation_per_class,
            image_size=args.image_size,
            epochs=args.epochs,
            batch_size=args.batch_size,
            seed=args.seed,
            device=args.device,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
