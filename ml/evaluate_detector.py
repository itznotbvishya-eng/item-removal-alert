"""Evaluate object-detector predictions: precision, recall, F1, and false-alert rate."""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Box:
    class_id: int
    cx: float
    cy: float
    w: float
    h: float
    confidence: float = 1.0

    def to_xyxy(self) -> tuple[float, float, float, float]:
        return (
            self.cx - self.w / 2.0,
            self.cy - self.h / 2.0,
            self.cx + self.w / 2.0,
            self.cy + self.h / 2.0,
        )


def compute_iou(a: Box, b: Box) -> float:
    ax1, ay1, ax2, ay2 = a.to_xyxy()
    bx1, by1, bx2, by2 = b.to_xyxy()
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
    inter = iw * ih
    if inter <= 0.0:
        return 0.0
    area_a = max(1e-9, (ax2 - ax1) * (ay2 - ay1))
    area_b = max(1e-9, (bx2 - bx1) * (by2 - by1))
    return inter / (area_a + area_b - inter)


def load_yolo_boxes(label_path: Path) -> list[Box]:
    if not label_path.exists():
        return []
    boxes: list[Box] = []
    for line in label_path.read_text(encoding="utf-8").splitlines():
        parts = line.strip().split()
        if len(parts) != 5:
            continue
        cls_id = int(parts[0])
        cx, cy, w, h = (float(v) for v in parts[1:])
        boxes.append(Box(class_id=cls_id, cx=cx, cy=cy, w=w, h=h))
    return boxes


def evaluate_predictions(
    labels_dir: Path,
    predictions: dict[str, list[dict[str, float | int]]],
    iou_threshold: float = 0.5,
    conf_threshold: float = 0.5,
) -> dict[str, object]:
    """Compute precision, recall, F1, and background false-alert rate."""
    label_files = sorted(labels_dir.glob("*.txt"))
    tp = 0
    fp = 0
    fn = 0
    bg_total = 0
    bg_false_positives = 0

    for lbl_file in label_files:
        stem = lbl_file.stem
        gt_boxes = load_yolo_boxes(lbl_file)
        raw_preds = predictions.get(stem, [])
        pred_boxes = sorted(
            [
                Box(
                    class_id=int(p["class_id"]),
                    cx=float(p["cx"]),
                    cy=float(p["cy"]),
                    w=float(p["w"]),
                    h=float(p["h"]),
                    confidence=float(p.get("confidence", 1.0)),
                )
                for p in raw_preds
                if float(p.get("confidence", 1.0)) >= conf_threshold
            ],
            key=lambda b: b.confidence,
            reverse=True,
        )

        if not gt_boxes:
            bg_total += 1
            if pred_boxes:
                bg_false_positives += 1
                fp += len(pred_boxes)
            continue

        matched_gt: set[int] = set()
        for pred in pred_boxes:
            best_idx = -1
            best_iou = 0.0
            for idx, gt in enumerate(gt_boxes):
                if idx in matched_gt or gt.class_id != pred.class_id:
                    continue
                iou = compute_iou(pred, gt)
                if iou >= iou_threshold and iou > best_iou:
                    best_iou = iou
                    best_idx = idx
            if best_idx >= 0:
                matched_gt.add(best_idx)
                tp += 1
            else:
                fp += 1
        fn += len(gt_boxes) - len(matched_gt)

    # Compute confidence-ranked AP@iou_threshold (single-pool mAP@0.5 proxy)
    ranked_matches: list[tuple[float, int]] = []
    total_gt = 0
    for lbl_file in label_files:
        stem = lbl_file.stem
        gt_boxes = load_yolo_boxes(lbl_file)
        total_gt += len(gt_boxes)
        raw_preds = predictions.get(stem, [])
        pred_boxes = sorted(
            [
                Box(
                    class_id=int(p["class_id"]),
                    cx=float(p["cx"]),
                    cy=float(p["cy"]),
                    w=float(p["w"]),
                    h=float(p["h"]),
                    confidence=float(p.get("confidence", 1.0)),
                )
                for p in raw_preds
            ],
            key=lambda b: b.confidence,
            reverse=True,
        )
        matched_gt_ap: set[int] = set()
        for pred in pred_boxes:
            best_idx = -1
            best_iou = 0.0
            for idx, gt in enumerate(gt_boxes):
                if idx in matched_gt_ap or gt.class_id != pred.class_id:
                    continue
                iou = compute_iou(pred, gt)
                if iou >= iou_threshold and iou > best_iou:
                    best_iou = iou
                    best_idx = idx
            if best_idx >= 0:
                matched_gt_ap.add(best_idx)
                ranked_matches.append((pred.confidence, 1))
            else:
                ranked_matches.append((pred.confidence, 0))

    ap50 = 0.0
    if total_gt > 0 and ranked_matches:
        ranked_matches.sort(key=lambda item: item[0], reverse=True)
        cum_tp = 0
        cum_fp = 0
        recalls: list[float] = [0.0]
        precisions: list[float] = [1.0]
        for _, is_tp in ranked_matches:
            if is_tp:
                cum_tp += 1
            else:
                cum_fp += 1
            recalls.append(cum_tp / total_gt)
            precisions.append(cum_tp / (cum_tp + cum_fp))
        for i in range(len(precisions) - 2, -1, -1):
            precisions[i] = max(precisions[i], precisions[i + 1])
        ap50 = sum((recalls[i] - recalls[i - 1]) * precisions[i] for i in range(1, len(recalls)))

    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    false_alert_rate = bg_false_positives / bg_total if bg_total > 0 else 0.0

    return {
        "images_evaluated": len(label_files),
        "background_images": bg_total,
        "true_positives": tp,
        "false_positives": fp,
        "false_negatives": fn,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "map_50": round(ap50, 4),
        "false_alert_rate": round(false_alert_rate, 4),
        "iou_threshold": iou_threshold,
        "conf_threshold": conf_threshold,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate object detector predictions.")
    parser.add_argument("--labels-dir", type=Path, required=True)
    parser.add_argument("--predictions", type=Path, required=True)
    parser.add_argument("--iou-threshold", type=float, default=0.5)
    parser.add_argument("--conf-threshold", type=float, default=0.5)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    preds = json.loads(args.predictions.read_text(encoding="utf-8"))
    report = evaluate_predictions(
        labels_dir=args.labels_dir,
        predictions=preds,
        iou_threshold=args.iou_threshold,
        conf_threshold=args.conf_threshold,
    )
    rendered = json.dumps(report, indent=2)
    print(rendered)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(rendered + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
