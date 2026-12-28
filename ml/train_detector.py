"""Optional training CLI wrapper (Ultralytics YOLO -> ONNX export + SHA-256 hash)."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest().lower()


def main() -> None:
    parser = argparse.ArgumentParser(description="Train a custom object detector (optional).")
    parser.add_argument("--data", type=Path, required=True, help="Path to dataset.yaml")
    parser.add_argument("--weights", default="yolov8n.pt", help="Base checkpoint path/name")
    parser.add_argument("--epochs", type=int, default=30)
    parser.add_argument("--imgsz", type=int, default=640)
    parser.add_argument("--project", type=Path, default=Path("ml/runs"))
    parser.add_argument("--export-onnx", action="store_true", help="Export best.pt to ONNX")
    args = parser.parse_args()

    try:
        from ultralytics import YOLO
    except ImportError as exc:
        raise SystemExit(
            "Optional ML dependencies are not installed. Run: pip install -r ml/requirements-ml.txt"
        ) from exc

    model = YOLO(args.weights)
    results = model.train(
        data=str(args.data),
        epochs=args.epochs,
        imgsz=args.imgsz,
        project=str(args.project),
        name="item_absence_detector",
    )
    save_dir = Path(results.save_dir)
    best_pt = save_dir / "weights" / "best.pt"
    print(f"Training complete. Best weights: {best_pt}")

    if args.export_onnx and best_pt.exists():
        trained = YOLO(str(best_pt))
        exported_path = Path(str(trained.export(format="onnx", imgsz=args.imgsz)))
        checksum = sha256_file(exported_path)
        print(f"Exported ONNX: {exported_path}")
        print(f"MODEL_SHA256={checksum}")


if __name__ == "__main__":
    main()
