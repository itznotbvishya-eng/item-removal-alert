# Optional Custom Object Detector Training & Evaluation

Training a custom model is **optional**. The website runs cleanly in **Demo Mode** and **Browser Camera Mode** without a GPU, ML libraries, or downloaded weights.

> **Privacy & Ethics Rule**: Never collect, label, or train on faces, personal identities, or covert footage. Only use staged, non-person objects (e.g., `laptop`, `backpack`, `box`, `book`, `bottle`) and appropriately licensed images.

## 1. Install Optional ML Dependencies

Keep training packages out of the main web runtime environment:

```powershell
python -m pip install -r ml/requirements-ml.txt
```

*(Or create a separate `.venv-ml` virtual environment.)*

## 2. Dataset Workflow

1. **Collect or source images**: Capture staged photos of your chosen target object on a fixed tabletop/desk plus background-only images (with the object absent, varied lighting, shadows, and mild occlusion).
2. **Label bounding boxes**: Use a local labeling tool (e.g., LabelImg or CVAT) in YOLO format (`class_id cx cy w h`, normalized `[0, 1]`).
   - Place raw images in `ml/raw/images/`
   - Place matching `.txt` label files in `ml/raw/labels/` (background-only images may have an empty `.txt` file or no `.txt` file)
3. **Verify classes & split into `train` / `val` / `test`**:

```powershell
python ml/prepare_dataset.py `
  --images-dir ml/raw/images `
  --labels-dir ml/raw/labels `
  --out-dir ml/datasets/staged_item `
  --classes laptop `
  --seed 42
```

This script:
- Rejects disallowed privacy classes (`person`, `face`, `human`, `man`, `woman`, `child`).
- Checks bounding-box bounds `[0, 1]`.
- Deterministically splits images into `train/` (70%), `val/` (15%), and `test/` (15%).
- Writes `ml/datasets/staged_item/dataset.yaml` and `split_summary.json`.

## 3. Train & Export to ONNX (Optional)

Requires `ultralytics` (installed via `ml/requirements-ml.txt`) and a user-supplied base checkpoint or internet access if you choose to fetch one outside CI:

```powershell
python ml/train_detector.py `
  --data ml/datasets/staged_item/dataset.yaml `
  --weights yolov8n.pt `
  --epochs 30 `
  --imgsz 640 `
  --export-onnx
```

The script prints the **SHA-256 checksum** of the exported `.onnx` model. Move it into `models/` (git-ignored) and set in `.env`:

```env
DETECTOR_MODE=opencv_dnn
MODEL_PATH=./models/your_trained_model.onnx
MODEL_SHA256=<printed-64-char-hex-sha256>
MODEL_CLASSES_PATH=./models/classes.txt
```

## 4. Evaluate Precision, Recall & False-Alert Rate

Evaluate any detector's predictions against the held-out `test` split (works without a GPU or ML framework):

```powershell
python ml/evaluate_detector.py `
  --labels-dir ml/datasets/staged_item/labels/test `
  --predictions ml/runs/test_predictions.json `
  --iou-threshold 0.5 `
  --conf-threshold 0.5 `
  --out ml/runs/eval_report.json
```

Expected `test_predictions.json` format (mapping image stem → list of predicted boxes):

```json
{
  "img_001": [{"class_id": 0, "confidence": 0.91, "cx": 0.5, "cy": 0.5, "w": 0.2, "h": 0.2}],
  "bg_001": []
}
```

### Metrics Recorded
- **Precision**: `TP / (TP + FP)` — how often a predicted target box is actually the target item.
- **Recall**: `TP / (TP + FN)` — how often the present target item is detected.
- **F1 Score**: Harmonic mean of precision and recall.
- **mAP@0.5 (`map_50`)**: Confidence-ranked interpolated average precision at IoU ≥ 0.50.
- **False-Alert Rate (Object-Absent Backgrounds)**: `background_images_with_spurious_detection / total_background_images`.

`prepare_dataset.py` also detects duplicate images across splits by SHA-256 hash (preventing train/val/test data leakage) and records `dataset_source` / `dataset_license` in `split_summary.json`. `train_detector.py` saves `model_metadata.json` alongside the trained weights (class names, training config, provenance, ONNX SHA-256, and limitations).

## 5. Model Limitations

- Small staged datasets generalize poorly to unseen rooms, camera angles, or drastic lighting changes.
- Temporary occlusion, shadows, glare, and reflections can cause low-confidence misses or false detections.
- Always pair detector output with the application's **absence delay** and **human review**; never treat model output as proof of theft or intent.
- No training datasets, runs, or `.onnx` weights are committed to Git.

## 6. External Dataset Attribution

- **Dataset**: Roboflow Universe `aahanaproject/laptop-toapp`, version `7`
- **Source URL**: https://universe.roboflow.com/aahanaproject/laptop-toapp (dataset version: https://universe.roboflow.com/aahanaproject/laptop-toapp/dataset/7)
- **License**: **CC BY 4.0**
- **Local ignored path**: `ml/datasets/laptop_roboflow_v7/` (excluded from Git via `.gitignore`)
