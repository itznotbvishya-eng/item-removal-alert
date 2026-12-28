"""Prepare and validate a YOLO-format object-absence dataset with train/val/test splits."""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import shutil
from pathlib import Path

DISALLOWED_CLASSES = {"person", "face", "human", "man", "woman", "child"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


def validate_classes(classes: list[str]) -> list[str]:
    """Normalize class names and reject person/face/identity classes."""
    cleaned: list[str] = []
    for raw in classes:
        name = raw.strip().lower()
        if not name:
            continue
        if name in DISALLOWED_CLASSES:
            raise ValueError(f"Disallowed privacy class name: {name!r}")
        cleaned.append(name)
    if not cleaned:
        raise ValueError("At least one target object class must be provided.")
    return cleaned


def validate_label_file(label_path: Path, num_classes: int) -> int:
    """Validate one YOLO label file; return number of bounding boxes."""
    if not label_path.exists():
        return 0
    count = 0
    for lineno, line in enumerate(label_path.read_text(encoding="utf-8").splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        parts = stripped.split()
        if len(parts) != 5:
            raise ValueError(f"{label_path}:{lineno}: expected 5 values, got {len(parts)}")
        cls_id = int(parts[0])
        if cls_id < 0 or cls_id >= num_classes:
            raise ValueError(f"{label_path}:{lineno}: class_id {cls_id} out of range")
        cx, cy, w, h = (float(v) for v in parts[1:])
        if not (0.0 <= cx <= 1.0 and 0.0 <= cy <= 1.0 and 0.0 < w <= 1.0 and 0.0 < h <= 1.0):
            raise ValueError(f"{label_path}:{lineno}: normalized bbox out of range")
        count += 1
    return count


def _image_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def split_dataset(
    images_dir: Path,
    labels_dir: Path,
    out_dir: Path,
    classes: list[str],
    train_ratio: float = 0.7,
    val_ratio: float = 0.15,
    seed: int = 42,
    dataset_source: str = "self-staged",
    dataset_license: str = "local-project-use-only",
) -> dict[str, object]:
    """Deterministically validate and split images/labels into train/val/test folders."""
    safe_classes = validate_classes(classes)
    if not (0.0 < train_ratio < 1.0 and 0.0 <= val_ratio < 1.0 and train_ratio + val_ratio < 1.0):
        raise ValueError("Split ratios must satisfy train > 0, val >= 0, train + val < 1.")

    images = sorted(
        p for p in images_dir.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS
    )
    if not images:
        raise ValueError(f"No supported images found in {images_dir}")

    # Validate labels & detect duplicate image bytes (prevents train/val/test leakage)
    seen_hashes: dict[str, str] = {}
    duplicate_files: list[str] = []
    total_boxes = 0
    background_images = 0
    for img in images:
        img_hash = _image_sha256(img)
        if img_hash in seen_hashes:
            duplicate_files.append(f"{img.name} == {seen_hashes[img_hash]}")
        else:
            seen_hashes[img_hash] = img.name

        lbl = labels_dir / f"{img.stem}.txt"
        n_boxes = validate_label_file(lbl, len(safe_classes))
        total_boxes += n_boxes
        if n_boxes == 0:
            background_images += 1

    if duplicate_files:
        raise ValueError(
            "Duplicate images detected (risk of train/val/test data leakage): "
            + ", ".join(duplicate_files[:5])
        )

    rng = random.Random(seed)  # noqa: S311
    shuffled = list(images)
    rng.shuffle(shuffled)

    n = len(shuffled)
    n_train = max(1, int(n * train_ratio))
    n_val = int(n * val_ratio)
    splits = {
        "train": shuffled[:n_train],
        "val": shuffled[n_train : n_train + n_val],
        "test": shuffled[n_train + n_val :],
    }

    for split_name, items in splits.items():
        img_dst = out_dir / "images" / split_name
        lbl_dst = out_dir / "labels" / split_name
        img_dst.mkdir(parents=True, exist_ok=True)
        lbl_dst.mkdir(parents=True, exist_ok=True)
        for img in items:
            shutil.copy2(img, img_dst / img.name)
            src_lbl = labels_dir / f"{img.stem}.txt"
            dst_lbl = lbl_dst / f"{img.stem}.txt"
            if src_lbl.exists():
                shutil.copy2(src_lbl, dst_lbl)
            else:
                dst_lbl.write_text("", encoding="utf-8")

    yaml_lines = [
        f"path: {out_dir.resolve().as_posix()}",
        "train: images/train",
        "val: images/val",
        "test: images/test",
        "",
        "names:",
    ]
    for idx, cls_name in enumerate(safe_classes):
        yaml_lines.append(f"  {idx}: {cls_name}")
    (out_dir / "dataset.yaml").write_text("\n".join(yaml_lines) + "\n", encoding="utf-8")

    summary: dict[str, object] = {
        "classes": safe_classes,
        "dataset_source": dataset_source,
        "dataset_license": dataset_license,
        "total_images": n,
        "total_boxes": total_boxes,
        "background_images": background_images,
        "counts": {k: len(v) for k, v in splits.items()},
        "duplicate_images_found": 0,
        "seed": seed,
    }
    (out_dir / "split_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate and split a YOLO object dataset.")
    parser.add_argument("--images-dir", type=Path, required=True)
    parser.add_argument("--labels-dir", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--classes", nargs="+", required=True)
    parser.add_argument("--train-ratio", type=float, default=0.7)
    parser.add_argument("--val-ratio", type=float, default=0.15)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    summary = split_dataset(
        images_dir=args.images_dir,
        labels_dir=args.labels_dir,
        out_dir=args.out_dir,
        classes=args.classes,
        train_ratio=args.train_ratio,
        val_ratio=args.val_ratio,
        seed=args.seed,
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
