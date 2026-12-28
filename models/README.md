# Model Weights Directory

Model weights are intentionally excluded from Git to keep the repository clean and avoid distributing unverified binaries.

## Using Mock Mode (Recommended for Development, CI, and Quick Demo)

No model file is required when `DETECTOR_MODE=mock`. The application uses a deterministic mock detector paired with a synthetic camera source (no webcam or downloads required).

## Using an Approved Local ONNX Model

If you want to run with `DETECTOR_MODE=opencv_dnn`:

1. Obtain an approved object-detection ONNX model (for example, an officially published COCO-trained YOLOv5n/YOLOv8n ONNX export from a trusted source you verify).
2. Place the `.onnx` file in this directory (it is git-ignored).
3. Compute its SHA-256 checksum:
   - Linux/macOS: `sha256sum models/your-model.onnx`
   - Windows PowerShell: `Get-FileHash models\your-model.onnx -Algorithm SHA256`
4. Set environment variables in `.env`:
   ```env
   DETECTOR_MODE=opencv_dnn
   MODEL_PATH=./models/your-model.onnx
   MODEL_SHA256=<expected-64-char-hex-sha256>
   ```
5. On startup, the application verifies the SHA-256 checksum before loading the model with OpenCV DNN. If the file is missing, unreadable, fails checksum verification, or fails to load, the detector reports a clear degraded/offline status rather than claiming monitoring is active.
