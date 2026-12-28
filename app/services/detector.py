"""Detector interface, validation, deterministic MockDetector, and OpenCV DNN loader."""

from __future__ import annotations

import hashlib
import logging
import math
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

logger = logging.getLogger(__name__)

# Neutral, non-person object classes supported by default in mock & UI selector
DEFAULT_ALLOWED_CLASSES = (
    "laptop",
    "backpack",
    "box",
    "book",
    "bottle",
    "chair",
    "suitcase",
    "keyboard",
    "cell phone",
)

# Classes explicitly disallowed to uphold privacy / no-people-tracking policy
DISALLOWED_CLASSES = {"person", "face", "human", "man", "woman", "child"}


@dataclass(frozen=True)
class BoundingBox:
    """Normalized bounding box [0.0, 1.0] for a detected object."""

    x1: float
    y1: float
    x2: float
    y2: float

    def is_valid(self) -> bool:
        coords = (self.x1, self.y1, self.x2, self.y2)
        if not all(math.isfinite(c) for c in coords):
            return False
        if not (0.0 <= self.x1 < self.x2 <= 1.0):
            return False
        return 0.0 <= self.y1 < self.y2 <= 1.0

    @property
    def center(self) -> tuple[float, float]:
        return ((self.x1 + self.x2) / 2.0, (self.y1 + self.y2) / 2.0)


@dataclass(frozen=True)
class Detection:
    """Validated single-object detection result."""

    class_name: str
    confidence: float
    bbox: BoundingBox


@dataclass(frozen=True)
class Region:
    """Normalized monitored area [0.0, 1.0]."""

    x: float
    y: float
    w: float
    h: float

    def contains_point(self, px: float, py: float) -> bool:
        return self.x <= px <= (self.x + self.w) and self.y <= py <= (self.y + self.h)

    def overlaps_box(self, box: BoundingBox, min_iou: float = 0.05) -> bool:
        """Return True if box center is inside region or IoU meets threshold."""
        cx, cy = box.center
        if self.contains_point(cx, cy):
            return True
        rx2 = self.x + self.w
        ry2 = self.y + self.h
        ix1 = max(self.x, box.x1)
        iy1 = max(self.y, box.y1)
        ix2 = min(rx2, box.x2)
        iy2 = min(ry2, box.y2)
        iw = max(0.0, ix2 - ix1)
        ih = max(0.0, iy2 - iy1)
        inter = iw * ih
        if inter <= 0.0:
            return False
        box_area = max(1e-9, (box.x2 - box.x1) * (box.y2 - box.y1))
        reg_area = max(1e-9, self.w * self.h)
        union = box_area + reg_area - inter
        return (inter / union) >= min_iou


def validate_detection(raw: Any) -> Detection | None:
    """Validate a raw detection object; reject malformed, NaN, out-of-range, or person classes."""
    if not isinstance(raw, Detection):
        return None
    label = str(raw.class_name).strip().lower()
    if not label or label in DISALLOWED_CLASSES:
        return None
    if not isinstance(raw.confidence, (int, float)) or not math.isfinite(raw.confidence):
        return None
    if not (0.0 <= float(raw.confidence) <= 1.0):
        return None
    if not isinstance(raw.bbox, BoundingBox) or not raw.bbox.is_valid():
        return None
    return Detection(class_name=label, confidence=float(raw.confidence), bbox=raw.bbox)


def compute_sha256(file_path: Path) -> str:
    """Compute hex SHA-256 checksum of a local file."""
    digest = hashlib.sha256()
    with file_path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest().lower()


class DetectorError(RuntimeError):
    """Raised when detector model loading or inference fails safely."""


class ObjectDetector(ABC):
    """Abstract interface allowing mock and future object detectors to be swapped cleanly."""

    @property
    @abstractmethod
    def name(self) -> str: ...

    @property
    @abstractmethod
    def is_ready(self) -> bool: ...

    @property
    @abstractmethod
    def status_message(self) -> str: ...

    @abstractmethod
    def detect(self, frame: np.ndarray, target_class: str) -> list[Detection]:
        """Run detection on a BGR frame and return validated detections."""


class MockDetector(ObjectDetector):
    """Deterministic mock detector requiring no webcam or downloaded model weights."""

    def __init__(self, initial_present: bool = True, confidence: float = 0.92) -> None:
        self._lock = threading.Lock()
        self._present = initial_present
        self._confidence = confidence
        self._custom_detections: list[Any] | None = None
        self._fail_error: str | None = None

    @property
    def name(self) -> str:
        return "mock"

    @property
    def is_ready(self) -> bool:
        with self._lock:
            return self._fail_error is None

    @property
    def status_message(self) -> str:
        with self._lock:
            if self._fail_error:
                return f"Mock detector fault: {self._fail_error}"
            return "Mock detector active (synthetic mode; no real camera or model required)."

    def set_item_present(self, present: bool, confidence: float | None = None) -> None:
        """Toggle whether the synthetic target object is detected in the monitored region."""
        with self._lock:
            self._present = bool(present)
            if confidence is not None:
                self._confidence = float(confidence)
            self._custom_detections = None

    def set_custom_detections(self, detections: list[Any] | None) -> None:
        """Inject explicit detection outputs (including malformed entries for testing)."""
        with self._lock:
            self._custom_detections = detections

    def set_failure(self, message: str | None) -> None:
        """Simulate detector failure state."""
        with self._lock:
            self._fail_error = message

    def is_item_present_flag(self) -> bool:
        with self._lock:
            return self._present

    def detect(self, frame: np.ndarray, target_class: str) -> list[Detection]:
        with self._lock:
            if self._fail_error:
                raise DetectorError(self._fail_error)
            if self._custom_detections is not None:
                raw_items = list(self._custom_detections)
            elif self._present:
                raw_items = [
                    Detection(
                        class_name=target_class.strip().lower(),
                        confidence=self._confidence,
                        bbox=BoundingBox(x1=0.38, y1=0.38, x2=0.62, y2=0.62),
                    )
                ]
            else:
                raw_items = []

        valid: list[Detection] = []
        for item in raw_items:
            checked = validate_detection(item)
            if checked is not None:
                valid.append(checked)
        return valid


def parse_yolo_outputs(
    outputs: Any,
    classes: list[str],
    target_class: str,
    input_size: int = 640,
    min_confidence: float = 0.25,
    nms_threshold: float = 0.45,
) -> list[Detection]:
    """Parse YOLOv5 (1, N, 5+C) or Ultralytics YOLOv8 (1, 4+C, N) ONNX output arrays."""
    if outputs is None:
        return []
    try:
        arr = np.asarray(outputs, dtype=np.float32)
    except (TypeError, ValueError):
        return []

    if arr.ndim == 3 and arr.shape[0] == 1:
        arr = arr[0]
    if arr.ndim != 2 or arr.size == 0:
        return []

    # Ultralytics YOLOv8/v11 exports shape (4 + num_classes, num_anchors) -> transpose
    num_classes = len(classes)
    is_yolov8_layout = arr.shape[0] == (4 + num_classes) and arr.shape[1] > arr.shape[0]
    if is_yolov8_layout:
        arr = arr.T
        has_objectness = False
    elif arr.shape[1] == (5 + num_classes):
        has_objectness = True
    elif arr.shape[1] == (4 + num_classes):
        has_objectness = False
    elif arr.shape[1] >= 6:
        has_objectness = True
    else:
        return []

    target = target_class.strip().lower()
    if target in DISALLOWED_CLASSES:
        return []

    raw_boxes: list[list[float]] = []
    raw_scores: list[float] = []
    candidates: list[Detection] = []

    for row in arr:
        scores = row[5:] if has_objectness else row[4:]
        if scores.size == 0:
            continue
        class_id = int(np.argmax(scores))
        if class_id < 0 or class_id >= num_classes:
            continue
        label = classes[class_id]
        if label in DISALLOWED_CLASSES or label != target:
            continue
        obj_conf = float(row[4]) if has_objectness else 1.0
        cls_conf = float(scores[class_id])
        conf = obj_conf * cls_conf
        if not math.isfinite(conf) or conf < min_confidence or conf > 1.0:
            continue
        cx, cy, w, h = (
            float(row[0]) / input_size,
            float(row[1]) / input_size,
            float(row[2]) / input_size,
            float(row[3]) / input_size,
        )
        x1 = max(0.0, min(1.0, cx - w / 2.0))
        y1 = max(0.0, min(1.0, cy - h / 2.0))
        x2 = max(0.0, min(1.0, cx + w / 2.0))
        y2 = max(0.0, min(1.0, cy + h / 2.0))
        box = BoundingBox(x1, y1, x2, y2)
        checked = validate_detection(Detection(label, conf, box))
        if checked is None:
            continue
        raw_boxes.append([x1, y1, x2 - x1, y2 - y1])
        raw_scores.append(checked.confidence)
        candidates.append(checked)

    if not candidates:
        return []

    indices = cv2.dnn.NMSBoxes(raw_boxes, raw_scores, min_confidence, nms_threshold)
    if len(indices) == 0:
        return []
    kept: list[Detection] = []
    for idx in np.asarray(indices).reshape(-1):
        kept.append(candidates[int(idx)])
    return kept


class OpenCVDNNDetector(ObjectDetector):
    """OpenCV DNN ONNX detector with mandatory SHA-256 checksum verification before load."""

    def __init__(
        self,
        model_path: str,
        expected_sha256: str,
        classes_path: str = "",
        input_size: int = 640,
    ) -> None:
        self._model_path = Path(model_path) if model_path else None
        self._expected_sha256 = expected_sha256.strip().lower()
        self._classes_path = Path(classes_path) if classes_path else None
        self._input_size = input_size
        self._net: Any = None
        self._classes: list[str] = list(DEFAULT_ALLOWED_CLASSES)
        self._ready = False
        self._status = "Detector not initialized."
        self._load()

    @property
    def name(self) -> str:
        return "opencv_dnn"

    @property
    def is_ready(self) -> bool:
        return self._ready

    @property
    def status_message(self) -> str:
        return self._status

    def _load(self) -> None:
        if self._model_path is None or not str(self._model_path).strip():
            self._status = "Model path is not configured."
            return
        if not self._model_path.exists() or not self._model_path.is_file():
            self._status = "Configured model file was not found."
            return
        if len(self._expected_sha256) != 64 or not all(
            ch in "0123456789abcdef" for ch in self._expected_sha256
        ):
            self._status = "MODEL_SHA256 must be a valid 64-character hex SHA-256 checksum."
            return
        try:
            actual_hash = compute_sha256(self._model_path)
        except OSError:
            self._status = "Unable to read model file for checksum verification."
            return
        if actual_hash != self._expected_sha256:
            self._status = "Model checksum verification failed. Refusing to load unverified model."
            return

        if self._model_path.suffix.lower() not in {".onnx"}:
            self._status = "Unsupported model format. Only verified .onnx files are supported."
            return

        if self._classes_path and self._classes_path.exists() and self._classes_path.is_file():
            try:
                loaded = [
                    line.strip().lower()
                    for line in self._classes_path.read_text(encoding="utf-8").splitlines()
                    if line.strip()
                ]
                if loaded:
                    self._classes = loaded
            except OSError:
                logger.warning("Could not read MODEL_CLASSES_PATH; using default class list.")

        try:
            self._net = cv2.dnn.readNetFromONNX(str(self._model_path))
            self._ready = True
            self._status = "OpenCV DNN model verified and ready."
        except Exception:
            self._ready = False
            self._status = "OpenCV failed to load the configured ONNX model."

    def detect(self, frame: np.ndarray, target_class: str) -> list[Detection]:
        if not self._ready or self._net is None:
            raise DetectorError(self._status)
        if frame is None or frame.size == 0 or len(frame.shape) != 3:
            raise DetectorError("Malformed frame passed to detector.")

        blob = cv2.dnn.blobFromImage(
            frame, 1.0 / 255.0, (self._input_size, self._input_size), swapRB=True, crop=False
        )
        self._net.setInput(blob)
        outputs = self._net.forward()
        return parse_yolo_outputs(
            outputs=outputs,
            classes=self._classes,
            target_class=target_class,
            input_size=self._input_size,
        )
