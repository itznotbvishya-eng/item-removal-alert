"""Camera capture abstraction: synthetic demo camera and explicit OpenCV camera."""

from __future__ import annotations

import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass

import cv2
import numpy as np


@dataclass(frozen=True)
class CapturedFrame:
    """Frame with monotonic capture timestamp for staleness checks."""

    image: np.ndarray
    captured_monotonic: float


def validate_frame(frame: CapturedFrame | None, max_age_seconds: float) -> bool:
    """Reject missing, malformed, empty, or stale frames."""
    if frame is None:
        return False
    age = time.monotonic() - frame.captured_monotonic
    if age < 0 or age > max_age_seconds:
        return False
    img = frame.image
    if img is None or not isinstance(img, np.ndarray) or img.size == 0:
        return False
    if img.ndim != 3 or img.shape[2] != 3:
        return False
    h, w = img.shape[:2]
    return bool(h >= 16 and w >= 16)


class CameraSource(ABC):
    """Single explicitly configured camera source (never performs network discovery)."""

    @property
    @abstractmethod
    def is_open(self) -> bool: ...

    @property
    @abstractmethod
    def status_message(self) -> str: ...

    @abstractmethod
    def open(self) -> bool: ...

    @abstractmethod
    def read(self) -> CapturedFrame | None: ...

    @abstractmethod
    def close(self) -> None: ...


class SyntheticCamera(CameraSource):
    """Generates neutral staged-object frames for mock mode, demos, and automated tests."""

    def __init__(
        self,
        width: int = 640,
        height: int = 360,
        item_present_fn: Callable[[], bool] | None = None,
    ) -> None:
        self._width = width
        self._height = height
        self._item_present_fn = item_present_fn or (lambda: True)
        self._lock = threading.Lock()
        self._open = False
        self._simulated_error: str | None = None
        self._frame_count = 0

    @property
    def is_open(self) -> bool:
        with self._lock:
            return self._open and self._simulated_error is None

    @property
    def status_message(self) -> str:
        with self._lock:
            if self._simulated_error:
                return f"Camera offline: {self._simulated_error}"
            if self._open:
                return "Synthetic camera active (no physical webcam connected)."
            return "Synthetic camera stopped."

    def set_simulated_error(self, message: str | None) -> None:
        with self._lock:
            self._simulated_error = message

    def open(self) -> bool:
        with self._lock:
            if self._simulated_error:
                self._open = False
                return False
            self._open = True
            return True

    def read(self) -> CapturedFrame | None:
        with self._lock:
            if not self._open or self._simulated_error:
                return None
            self._frame_count += 1
            count = self._frame_count

        # Neutral light-gray tabletop canvas — zero people or personal imagery
        canvas = np.full((self._height, self._width, 3), 232, dtype=np.uint8)
        # Subtle tabletop band
        cv2.rectangle(
            canvas, (0, int(self._height * 0.18)), (self._width, self._height), (218, 222, 226), -1
        )
        # Subtle grid lines
        for x in range(80, self._width, 80):
            cv2.line(canvas, (x, 0), (x, self._height), (205, 210, 215), 1)
        for y in range(60, self._height, 60):
            cv2.line(canvas, (0, y), (self._width, y), (205, 210, 215), 1)

        if self._item_present_fn():
            # Draw neutral staged geometric object ("laptop/box") centered in the monitored region
            x1, y1 = int(self._width * 0.39), int(self._height * 0.39)
            x2, y2 = int(self._width * 0.61), int(self._height * 0.61)
            cv2.rectangle(canvas, (x1 + 6, y1 + 8), (x2 + 6, y2 + 8), (170, 175, 180), -1)
            cv2.rectangle(canvas, (x1, y1), (x2, y2), (72, 96, 128), -1)
            cv2.rectangle(canvas, (x1 + 6, y1 + 6), (x2 - 6, y2 - 18), (110, 145, 182), -1)
            cv2.putText(
                canvas,
                "STAGED ITEM",
                (x1 + 14, y1 + 42),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.5,
                (245, 248, 250),
                1,
                cv2.LINE_AA,
            )

        cv2.putText(
            canvas,
            f"SYNTHETIC TEST FEED #{count}",
            (14, 24),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.52,
            (80, 90, 100),
            1,
            cv2.LINE_AA,
        )
        return CapturedFrame(image=canvas, captured_monotonic=time.monotonic())

    def close(self) -> None:
        with self._lock:
            self._open = False


class OpenCVCamera(CameraSource):
    """Explicit single OpenCV camera source (device index or local test video path)."""

    def __init__(self, source: str) -> None:
        self._raw_source = str(source).strip()
        self._lock = threading.Lock()
        self._cap: cv2.VideoCapture | None = None
        self._status = "Camera not opened."

    @property
    def is_open(self) -> bool:
        with self._lock:
            return self._cap is not None and bool(self._cap.isOpened())

    @property
    def status_message(self) -> str:
        with self._lock:
            return self._status

    def open(self) -> bool:
        with self._lock:
            if not self._raw_source:
                self._status = "Camera source is empty."
                return False
            parsed: int | str = (
                int(self._raw_source) if self._raw_source.isdigit() else self._raw_source
            )
            try:
                cap = cv2.VideoCapture(parsed)
                if not cap.isOpened():
                    cap.release()
                    self._cap = None
                    self._status = "Camera unavailable, permission denied, or already in use."
                    return False
                self._cap = cap
                self._status = "Camera active."
                return True
            except Exception:
                self._cap = None
                self._status = "Failed to initialize configured camera source."
                return False

    def read(self) -> CapturedFrame | None:
        with self._lock:
            if self._cap is None or not self._cap.isOpened():
                self._status = "Camera disconnected or closed."
                return None
            ok, frame = self._cap.read()
            if not ok or frame is None:
                self._status = "Camera read failed (disconnected or end of stream)."
                return None
            return CapturedFrame(image=frame, captured_monotonic=time.monotonic())

    def close(self) -> None:
        with self._lock:
            if self._cap is not None:
                try:
                    self._cap.release()
                finally:
                    self._cap = None
            self._status = "Camera stopped."
