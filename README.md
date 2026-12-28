# Item Removal Alert

A local-first, privacy-focused college project that monitors **one fixed camera view** and alerts an authorized human reviewer when a configured object remains absent from a marked area longer than a configured delay.

> **Important Scope & Neutrality Notice**
> This system detects **whether a configured object is absent from a monitored area**.
> It **never** labels a person a thief, infers criminal intent, identifies individuals, or uses face recognition.
> Alerts use neutral wording such as **"Target item absent from monitored area."** and are strictly for human review.

## Problem Statement & Limitations

In labs, libraries, or staged demo desks, authorized reviewers may want to know when a specific piece of equipment (e.g., a laptop, box, or backpack) has been absent from a designated spot for more than a short period.

**Known limitations:**
- The system cannot determine *why* or *by whom* an object moved (it could be an authorized pickup, relocation, occlusion, lighting change, or detector miss).
- Shadows, reflections, camera movement, or temporary occlusion can affect detection confidence.
- The detector validates confidence and rejects malformed/stale frames, and uses an absence delay to avoid noisy alerts, but human judgment is always required.
- Continuous video recording is never enabled.

## Architecture Overview

- **FastAPI + Jinja2 Web UI**: Lightweight server-rendered HTML dashboard with strict Content-Security-Policy (no inline JS/CSS), CSRF protection, and role-based access control.
- **Authentication & RBAC (`app/api/auth.py`, `app/deps.py`, `app/core/security.py`)**: Argon2id password hashing, opaque server-side sessions (only SHA-256 hashes stored in SQLite), HTTP-only/SameSite cookies, session rotation on login, expiry/revocation, login rate limiting, and first-run Admin setup.
- **Camera Abstraction (`app/services/camera.py`)**:
  - `SyntheticCamera` (default): neutral geometric tabletop feed for demos/CI without a webcam.
  - `OpenCVCamera`: one explicitly configured local device index or test video file (no network scanning).
- **Detector Abstraction (`app/services/detector.py`)**:
  - `MockDetector` (default): deterministic simulated detections for dev, tests, and demos.
  - `OpenCVDNNDetector`: optional local ONNX model loader with mandatory SHA-256 checksum verification before loading.
- **Neutral State Machine (`app/services/state_machine.py`)**:
  `WAITING` → `ITEM_PRESENT` → `POSSIBLY_ABSENT` → `ALERT` → `CLEARED` (using monotonic clock elapsed time so wall-clock jumps cannot trigger false alerts).
- **Storage (`app/db/`)**: SQLite via SQLAlchemy 2.x with parameterized queries, foreign keys, WAL mode, busy timeout, and versioned idempotent migrations.
- **Snapshots (`app/services/snapshots.py`)**: OFF by default; when explicitly enabled by Admin, saves minimal JPEG stills with least-privilege permissions and automated retention cleanup.

## Local Setup & Run Instructions

### Option A: Python 3.11+ (Recommended for local dev)

```powershell
# 1. Create and activate a virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Install pinned dependencies
pip install -r requirements-dev.txt

# 3. Copy environment template and optionally set SESSION_SECRET
Copy-Item .env.example .env

# 4. Run in mock mode (no webcam or model weights required)
uvicorn app.main:get_app --factory --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000` in your browser.

### Option B: Docker Compose

```bash
docker compose up --build
```

The container runs as a non-root user on `http://127.0.0.1:8000` in mock mode by default, storing SQLite data in a persistent Docker volume.

## First-Run Admin Setup

There is **no default username or password**.
1. On first visit (`/`), you are redirected to `/setup`.
2. Create the initial **Admin** account (password: at least 10 characters with letters and numbers).
3. Once the first user is created, `/setup` and `POST /api/auth/setup` are permanently locked down.

> **Production note:** When `APP_ENV=production`, the app refuses to start unless `SESSION_SECRET` is set to a strong random string of at least 32 characters. Generate one with:
> `python -c "import secrets; print(secrets.token_urlsafe(48))"`

## Two Operating Modes

1. **Demo Mode (Default — no webcam or model needed)**
   - Uses the deterministic mock detector and synthetic tabletop feed.
   - Provides **Place Item in Area**, **Simulate Brief Miss**, and **Remove Item from Area** buttons on the Dashboard (`/`).
2. **Browser Camera Mode (Local in-browser processing)**
   - Switch to **Browser Camera Mode (Local)** on the Dashboard (`/`) as an Admin or Operator.
   - Uses `navigator.mediaDevices.getUserMedia` (allowed via `Permissions-Policy: camera=(self)`) and processes frames strictly inside browser memory via `RegionComparisonDetector` ([camera_mode.js](app/static/camera_mode.js)).
   - Zero video or image frames are uploaded or saved. Only neutral metadata (`trigger` / `return`) is sent to `POST /api/alerts/local-event`.
   - **Prototype limitation:** The browser frame-comparison prototype measures mean pixel change inside the marked region relative to a captured baseline. Shadows, reflections, lighting shifts, or occlusion can cause changes. It does not identify objects, people, or intent.

## Mock Mode & Demo Walkthrough

Mock mode (`DETECTOR_MODE=mock`, `CAMERA_MODE=synthetic`) is the default so anyone can run, test, and demo the project without a webcam or downloaded weights.

1. Complete `/setup` as Admin.
2. In **Admin**, optionally enable **Live image preview** (OFF by default) and set **Absence delay** to `5` seconds and **Confirm present frames** to `2` for a quick demo.
3. Return to **Dashboard** (`/`):
   - Notice the visible `CAMERA ACTIVE` indicator and synthetic feed with the monitored region box drawn.
   - Click **Remove Item from Area** → state moves from `ITEM_PRESENT` to `POSSIBLY_ABSENT`.
   - Wait past the configured delay → state moves to `ALERT` and creates **one** alert: `"Target item absent from monitored area."`
   - Click **Place Item in Area** to record the item returning, OR use **Acknowledge** / **Authorized Pickup** / **Dismiss**.
4. Open **Alerts** (`/alerts`) to inspect paginated history and the append-only audit trail.

## Camera & Model Configuration (Optional Real Mode)

To switch from mock mode to a real staged camera and ONNX object detector:

1. Place your approved `.onnx` model file inside `models/` (model weights are git-ignored; see [models/README.md](models/README.md)).
2. Compute the SHA-256 hash:
   ```powershell
   Get-FileHash models\your-model.onnx -Algorithm SHA256
   ```
3. Configure `.env`:
   ```env
   DETECTOR_MODE=opencv_dnn
   CAMERA_MODE=opencv
   CAMERA_SOURCE=0
   MODEL_PATH=./models/your-model.onnx
   MODEL_SHA256=<64-char-hex-sha256>
   ```
4. Restart the app. If the model is missing, fails checksum verification, or the camera is unavailable/in use, the dashboard shows a clear **degraded/offline** banner instead of falsely reporting monitoring as active.

## Optional: Train & Evaluate a Custom Object Detector

Training a custom model is **completely optional** — Demo Mode and Browser Camera Mode run without a GPU, ML libraries, or downloaded weights.

If you want to train and evaluate a custom non-person object detector (dataset validation & train/val/test split, optional Ultralytics YOLO training + ONNX export, SHA-256 verification, and precision/recall/false-alert rate evaluation), see [ml/README.md](ml/README.md).

## Pages & Key Features

- **Dashboard (`/`)**: Live status, camera-active indicator, uncertainty banner (`"Can’t confirm—check camera"` on low confidence, stale frames, or significant camera/lighting change), real processing speed (`ms / frame` or `Unavailable`), alert delay threshold, **Demo Mode** controls (including **Reset demo** with confirmation), and **Browser Camera Mode (Local)**.
- **Alerts (`/alerts`)**: Paginated alert history with clear **DEMO** vs **REAL** badges, plain-language evidence explanations (e.g., `"Target wasn’t detected for 12.0 seconds; alert threshold was 10.0 seconds."`), model name/version traceability, append-only timeline (`LAST_PRESENT` → `POSSIBLY_ABSENT` → `ALERT_TRIGGERED` → `ITEM_RETURNED` → reviewer actions), and UTC storage displayed in local time.
- **Evaluation (`/evaluation`)**: Displays **actual** measured results from a clearly identified labeled test set (precision, recall, false-alert rate, missed-detection rate, processing speed, lighting conditions: bright/dim/changed background, and staged scenarios: brief miss, partial occlusion, item returned, actual removal, different object). Shows **"Not evaluated yet"** when no real evaluation exists and rejects mock/demo names.
- **Admin (`/admin`)**: Drag-to-draw monitored region picker, target class/delay/model traceability settings, **Pre-Monitoring Setup Check** + staged test checklist, privacy defaults (preview and snapshots OFF by default), **Event History Deletion** (with explicit confirmation and demo/real separation), and user/role management.
- **Accessibility**: Keyboard-accessible controls, readable light/dark themes, text labels alongside color pills, and a live screen-reader announcer (`role="status"`, `aria-live="polite"`) for state changes and new alerts.

## Roles & Permissions

All permissions are enforced **server-side** on every route (`401` when unauthenticated, `403` when forbidden).

| Action | Admin | Operator | Viewer |
|---|:---:|:---:|:---:|
| View health check (`/api/health`) | Public | Public | Public |
| View live status & state | Yes | Yes | Yes |
| View alert list, details & audit log | Yes | Yes | Yes |
| View preview / snapshot (when enabled) | Yes | Yes | Yes |
| Acknowledge / dismiss alert | Yes | Yes | No |
| Mark alert as authorized pickup | Yes | Yes | No |
| Toggle mock demo item presence | Yes | Yes | No |
| Edit camera region, target class, delay, privacy & retention | Yes | No | No |
| Run manual snapshot cleanup | Yes | No | No |
| Create / disable / change role / delete users | Yes | No | No |

*Last-Admin protection:* The server prevents demoting, disabling, or deleting the last active Admin account (`409 Conflict`).

## Privacy & Retention Behavior

- **No covert recording** and **no continuous video storage**.
- **No person/face classes**: `person`, `face`, `human`, `man`, `woman`, and `child` are rejected by both configuration validation and detection validation.
- **Image previews are OFF by default** (`preview_enabled = false`).
- **Event snapshots are OFF by default** (`snapshots_enabled = false`). When enabled by an Admin, only a single minimal JPEG is saved in `SNAPSHOT_DIR` with restrictive permissions (`0700`/`0600` on POSIX), served only to authenticated users with path-traversal protection, and pruned automatically according to `snapshot_retention_hours`.
- Alert timestamps are stored in **UTC** and displayed in **local time** in the UI.

## Tests & CI

Run locally in mock mode (no webcam or internet required):

```bash
ruff check app tests
ruff format --check app tests
mypy app
pytest --cov=app --cov-report=term-missing
```

GitHub Actions (`.github/workflows/ci.yml`) runs on pushes and pull requests:
1. Installs pinned dependencies.
2. Runs `ruff` lint & format checks.
3. Runs `mypy` type checking.
4. Runs `pytest` in mock mode with coverage.
5. Builds the Docker container image.
6. Runs `pip-audit` dependency scanning and `gitleaks` secret scanning.

## Troubleshooting

- **Camera offline / unavailable / device already in use**: Close other apps using the webcam, verify `CAMERA_SOURCE` matches an explicit local device index (e.g. `0`) or test video file path, and check OS camera permissions.
- **Model checksum verification failed**: Recompute the SHA-256 hash of your `.onnx` file and update `MODEL_SHA256` in `.env`. Never skip verification.
- **Startup fails with `SESSION_SECRET` error**: In `production` mode, set a random `SESSION_SECRET` of at least 32 characters.
- **403 Invalid or missing CSRF token**: Refresh the page to obtain the latest session CSRF token before submitting actions.
- **409 Alert updated by another user**: Another reviewer modified the same alert concurrently; refresh to load the latest version.
