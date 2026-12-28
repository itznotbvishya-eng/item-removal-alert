"""Optional training CLI wrapper (Ultralytics YOLO -> ONNX export + SHA-256 hash)."""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest().lower()


def build_model_metadata(
    *,
    base_weights: str,
    data_yaml: str,
    epochs: int,
    imgsz: int,
    dataset_source: str,
    dataset_license: str,
    class_names: list[str],
    onnx_path: str | None = None,
    onnx_sha256: str | None = None,
    metrics: dict[str, float] | None = None,
) -> dict[str, object]:
    """Build reproducible metadata record for a trained object detector."""
    return {
        "created_at_utc": datetime.now(UTC).isoformat(),
        "base_weights": base_weights,
        "data_yaml": data_yaml,
        "training_config": {"epochs": epochs, "imgsz": imgsz},
        "dataset_source": dataset_source,
        "dataset_license": dataset_license,
        "class_names": class_names,
        "onnx_path": onnx_path,
        "onnx_sha256": onnx_sha256,
        "metrics": metrics or {},
        "limitations": (
            "Detects configured non-person objects only. Sensitive to lighting, shadows, "
            "occlusion, camera angle, and unseen backgrounds. Never proves theft or intent."
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Train a custom object detector (optional).")
    parser.add_argument("--data", type=Path, required=True, help="Path to dataset.yaml")
    parser.add_argument("--weights", default="yolov8n.pt", help="Base checkpoint path/name")
    parser.add_argument("--epochs", type=int, default=30)
    parser.add_argument("--imgsz", type=int, default=640)
    parser.add_argument("--project", type=Path, default=Path("ml/runs"))
    parser.add_argument("--export-onnx", action="store_true", help="Export best.pt to ONNX")
    parser.add_argument("--dataset-source", default="self-staged", help="Dataset provenance")
    parser.add_argument("--dataset-license", default="local-project-use-only", help="License note")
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

    onnx_path_str: str | None = None
    onnx_checksum: str | None = None
    if args.export_onnx and best_pt.exists():
        trained = YOLO(str(best_pt))
        exported_path = Path(str(trained.export(format="onnx", imgsz=args.imgsz)))
        onnx_checksum = sha256_file(exported_path)
        onnx_path_str = str(exported_path)
        print(f"Exported ONNX: {exported_path}")
        print(f"MODEL_SHA256={onnx_checksum}")

    names_map = getattr(model, "names", {})
    class_names = (
        [str(v) for _, v in sorted(names_map.items())] if isinstance(names_map, dict) else []
    )
    metadata = build_model_metadata(
        base_weights=args.weights,
        data_yaml=str(args.data),
        epochs=args.epochs,
        imgsz=args.imgsz,
        dataset_source=args.dataset_source,
        dataset_license=args.dataset_license,
        class_names=class_names,
        onnx_path=onnx_path_str,
        onnx_sha256=onnx_checksum,
    )
    meta_path = save_dir / "model_metadata.json"
    meta_path.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    print(f"Saved model metadata: {meta_path}")


if __name__ == "__main__":
    main()
