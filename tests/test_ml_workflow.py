"""Unit tests for the optional ML dataset splitter and detector evaluator."""

from __future__ import annotations

from pathlib import Path

import pytest

from ml.evaluate_detector import evaluate_predictions
from ml.prepare_dataset import split_dataset, validate_classes


def test_prepare_dataset_rejects_disallowed_classes() -> None:
    with pytest.raises(ValueError, match="Disallowed privacy class"):
        validate_classes(["laptop", "person"])
    with pytest.raises(ValueError, match="Disallowed privacy class"):
        validate_classes(["face"])


def test_split_dataset_creates_train_val_test(tmp_path: Path) -> None:
    raw_imgs = tmp_path / "raw" / "images"
    raw_lbls = tmp_path / "raw" / "labels"
    out_dir = tmp_path / "out"
    raw_imgs.mkdir(parents=True)
    raw_lbls.mkdir(parents=True)

    for idx in range(10):
        (raw_imgs / f"img_{idx:02d}.jpg").write_bytes(b"fake-jpeg")
        if idx < 7:
            (raw_lbls / f"img_{idx:02d}.txt").write_text("0 0.5 0.5 0.2 0.2\n", encoding="utf-8")
        else:
            # Background-only image (empty label)
            (raw_lbls / f"img_{idx:02d}.txt").write_text("", encoding="utf-8")

    summary = split_dataset(
        images_dir=raw_imgs,
        labels_dir=raw_lbls,
        out_dir=out_dir,
        classes=["laptop"],
        train_ratio=0.7,
        val_ratio=0.1,
        seed=42,
    )
    assert summary["total_images"] == 10
    assert summary["total_boxes"] == 7
    assert summary["background_images"] == 3
    assert summary["counts"] == {"train": 7, "val": 1, "test": 2}
    assert (out_dir / "dataset.yaml").exists()
    assert (out_dir / "split_summary.json").exists()


def test_evaluate_predictions_metrics(tmp_path: Path) -> None:
    lbl_dir = tmp_path / "labels"
    lbl_dir.mkdir()
    (lbl_dir / "obj_1.txt").write_text("0 0.5 0.5 0.4 0.4\n", encoding="utf-8")
    (lbl_dir / "obj_2.txt").write_text("0 0.5 0.5 0.4 0.4\n", encoding="utf-8")
    (lbl_dir / "bg_1.txt").write_text("", encoding="utf-8")
    (lbl_dir / "bg_2.txt").write_text("", encoding="utf-8")

    preds: dict[str, list[dict[str, float | int]]] = {
        # TP
        "obj_1": [{"class_id": 0, "confidence": 0.9, "cx": 0.5, "cy": 0.5, "w": 0.4, "h": 0.4}],
        # Below confidence threshold -> FN
        "obj_2": [{"class_id": 0, "confidence": 0.2, "cx": 0.5, "cy": 0.5, "w": 0.4, "h": 0.4}],
        # Background false positive
        "bg_1": [{"class_id": 0, "confidence": 0.8, "cx": 0.2, "cy": 0.2, "w": 0.2, "h": 0.2}],
        # True negative background
        "bg_2": [],
    }
    report = evaluate_predictions(lbl_dir, preds, iou_threshold=0.5, conf_threshold=0.5)
    assert report["true_positives"] == 1
    assert report["false_positives"] == 1
    assert report["false_negatives"] == 1
    assert report["precision"] == 0.5
    assert report["recall"] == 0.5
    assert report["f1"] == 0.5
    assert report["false_alert_rate"] == 0.5
