# Spec — `src/facegate/` (service, config, CLI, evaluation)

Sub-folders have their own specs: `vision/SPEC.md`, `gallery/SPEC.md`, `api/SPEC.md`.

## Files at this level
| File | Responsibility |
|---|---|
| `service.py` | `FaceService` — the only façade the API and CLI call: recognize, enroll, verify, detect, events, runtime settings, health, reembed |
| `auth.py` | `AuthService` — users (PBKDF2), sessions (hashed tokens), login audit + lockout, password and face sign-in, first-start admin |
| `quality.py` | Live-camera checks for face sign-in on SCRFD detections, each with a plain-language fix |
| `config.py` | Typed settings from `configs/config.yaml` (pydantic); `load_settings`, cached `get_settings`; `FG_CONFIG` / `FG_ROOT` overrides |
| `cli.py` | `facegate` command: `status`, `enroll-dir`, `identify`, `verify`, `evaluate`, `benchmark`, `reembed`, `user …` |
| `evaluation.py` | Threshold calibration: `collect_embeddings`, `pair_scores`, `roc_metrics`, `evaluate` |
| `metrics.py` | `Metrics` — in-memory stage latency (`detect:*`, `embed:*` per face, `match`, `request:*`), process/machine resources (psutil), recent decisions (merged repeats) for Model insights |
| `benchmark.py` | `facegate benchmark`: every model on disk alone (spawned process: load ms, RSS growth, p50/p95) + optional accuracy and 1:N sign-in simulation on a labelled folder → `paths.benchmark_report` |
| `__init__.py` | version |

## Configuration (`config.py`)
- Every tunable lives in `configs/config.yaml`; unknown values fail validation at startup.
- Relative paths resolve against the project root (`FG_ROOT`), so tests can use a temp folder.
- Operator-adjustable keys (`RUNTIME_KEYS` in `service.py`): `mode`, `fusion_threshold`, `margin`, `thresholds`,
  `log_recognitions`, `cooldown_seconds`. They are overlaid from `data/settings.json` (written by the Settings page /
  `PUT /settings`). Delete that file to return to YAML defaults.

## Enrollment rules (`FaceService.enroll`)
Checked per photo, in order; the first failure becomes the user-visible `reason`:
1. Person has fewer than `max_samples_per_person` (20) samples.
2. At least one face detected — the **largest** is used; a warning is added if there are several.
3. Face shorter side ≥ `min_face_px` (80).
4. Detection score ≥ `min_det_score` (0.70).
5. Sharpness ≥ `min_sharpness` (40).
6. Not a duplicate: rejected if it matches a **different** person at ≥ `duplicate_threshold` (0.55). The reason names
   them ("Already enrolled as X, employee ID Y") and the outcome carries `duplicate_of` for the console popup.
   `check_duplicate(img, person_id)` runs the same check without enrolling (guided capture's first photo).
   `enroll(..., dry_run=True)` applies all gates (photo limit counted across the batch) without storing anything.

Accepted → stores the aligned crop (if `store_thumbnails`) and one embedding per loaded model.
Raw uploaded photos are never stored.

### Guided capture (`FaceService.enrollment_guide`, `enrollment.guided`)
The console's guided capture calls `GET /enrollment/guide` for the pose `steps` plus the same gates as above
(`min_face_px`, `min_det_score`, `min_sharpness`, `max_samples_per_person`), polls `POST /detect` (which returns
`sharpness` and `pose {yaw, pitch}`) on the live video with a small detector input (`detect_size`) while a voice
walks the person through each direction (`phase_prompts`). Every frame that is centred (`max_center_offset`) and
passes the gates competes for each step whose yaw/pitch range it fits; the best frame per step is enrolled when the
scan ends. The scan is a timed tour (`phase_ms` per direction, ending early `best_window_ms` after its steps are
found); missing or rejected angles are retaken afterwards (`retake_phase_ms` per direction) until all pass or
`max_scan_ms` (2 min) is reached.
All photos then go through `enroll` unchanged — guided capture adds no server-side bypass.
Each step: `key`, `prompt`, `hint` (center/left/right/up/down), `yaw` and `pitch` as `[min, max]` or `null`.
`yaw` ≈ tan(angle), + = person turned to *their* left; − `pitch` = chin up. Except for `front` (absolute yaw), both
are measured from that person's own frontal capture, so left and right need the same turn even if the face rests
slightly turned. Defaults: front, slight left, left, slight right, right, chin up, chin down (7 photos). Chin up is deliberately easy (pitch ≤ −0.03 from frontal): landmark pitch moves only ≈ −0.05 on a normal chin-up.

## Recognition & events (`FaceService.recognize`)
- Uses `effective_mode` (falls back if a model is missing).
- Logs an event per face when `log_recognitions` (or the request's `log_events`) is on.
- **Cooldown:** a recognised person is logged at most once per `cooldown_seconds` (60); unknown/uncertain faces share
  one cooldown bucket per `source`, so a lingering visitor is not logged every frame. `log_unknown` can disable them.

## Verify (`FaceService.verify`)
Largest face from each image; per-model cosine vs threshold; decision follows the active mode. Nothing is stored.
No face in either image → `ValueError` → HTTP 422.

## CLI (`cli.py`)
```bash
facegate status                                  # model + gallery status (JSON)
facegate enroll-dir staff/ --department Ops      # staff/<Full Name>[__EMPID]/*.jpg; existing names get samples appended
facegate identify photo.jpg --mode strict
facegate verify a.jpg b.jpg
facegate evaluate eval_faces/ --target-far 1e-3 --out reports/evaluation.json
facegate reembed                                 # after adding or changing a recognizer
```

## Evaluation (`evaluation.py`)
Input `root/<person>/*.jpg` — ≥ 20 people, ≥ 3 images each, from the deployment camera, not the enrollment photos.
- Builds all genuine (same person) and impostor (different people) pairs.
- Reports per model and for `fusion`: AUC, EER (+ threshold placed midway into the score gap), genuine/impostor
  means, max impostor score, TAR at FAR 1e-2/1e-3/1e-4 (only when there are ≥ 1/FAR impostor pairs).
- `recommended`: lowest threshold with FAR ≤ `--target-far` and `reliable: true`; with too few impostor pairs it
  falls back to the EER point and marks `reliable: false`.

## Model insights (`metrics.py`, `benchmark.py`, `FaceService.insights`)
- **Live** (memory only, cleared on restart): `FacePipeline` times every detector run and every recognizer (÷ faces);
  `FaceService.recognize` and `AuthService.face_login` time the match and the whole request and add a **decision**:
  outcome, mode, decision score + threshold, runner-up, each model's score + threshold, detection score, and one
  sentence from `matcher.explain`. Sign-in also records framing hints, lockouts, liveness failures and "recognised but
  no linked login". Repeated identical outcomes (live video) merge into one entry with `repeats`. Last 25 per kind.
  Resources: this process's CPU (% of machine) and RSS, machine CPU/RAM (psutil).
- **Benchmark** (`facegate benchmark [root]`, `make benchmark DATA=…`, settings in `benchmark:`): for every known
  detector/recognizer file present (`vision/catalog.py` default names + the configured ones) a spawned process loads
  only that model through `FacePipeline` (recognizers with the detector file set to a missing name) and reports load
  time, RSS growth, p50/p95 over `runs`. With a labelled folder (≤ `max_people` × `max_images_per_person`, chosen by
  `seed`): ROC metrics per recognizer on disk and for the fusion of the enabled ones, and the sign-in simulation
  (`sign_in_curves`: people with > `enroll_per_person` photos enrolled with that many, the rest of their photos sign
  in; everyone else is a stranger; matcher rules incl. margin; rates over `threshold_grid`). Writes only aggregate
  numbers + machine info (CPU busy % before timing) to `paths.benchmark_report`; the dataset is named by folder only.
- `GET /api/v1/insights` = live + setup + per-model facts (`vision/catalog.py`: licence, commercial, architecture,
  source) + file size + the report.

## Sign-in (`auth.py`)
Collections `users`, `sessions`, `login_events` live in the gallery's MongoDB database (layout in `auth.py`;
indexes in `auth.ensure_indexes`). Usernames are unique case-insensitively via `username_key`.
- **Password**: PBKDF2-SHA256 (`auth.password_iterations`), per-user salt; unknown usernames are hashed against a
  dummy so timing does not reveal which accounts exist.
- **Sessions**: `secrets.token_urlsafe(32)` in the cookie; only its SHA-256 is stored; `auth.session_hours`;
  expired rows are purged on startup. Changing a password or removing a user ends their sessions.
- **Face sign-in** (checked in order): `auth.face_login` on and models loaded (503) → not locked (429) →
  `pipeline.detect` at `auth.detect_size` + `quality.analyze` (422 with the first piece of advice and the quality
  result; not logged, not counted) → `pipeline.embed` on that one face only → liveness, when a model is loaded and mode `enforce` (401) → `matcher.identify(…, auth.face_mode, auth.face_threshold)` must be `match`
  → the matched person must be linked to an active user (`users.person_id`, unique) → session with method `face`.
  There are no separate face templates: the People page's samples are the templates, and deleting the person
  unlinks the account (`ON DELETE SET NULL`).
- **Sign-in threshold** (`auth.face_threshold`, shipped 0.50 with `face_mode: fusion`): overrides the matching
  threshold for sign-in only (`Matcher.identify(threshold=…)`; in `strict` it additionally binds the fused score).
  Why separate: sign-in is 1:N against everyone enrolled, so a 1:1 false-accept rate is multiplied by the gallery
  size. LFW simulation (150 enrolled × 3 photos, 600 strangers, 322 genuine sign-ins, SFace + AuraFace): fusion 0.36
  accepted 2.2% of strangers per frame, 0.45 → 0.17%, 0.50 → 0/600 (max stranger 0.481) with 97.2% of genuine
  frames passing and no wrong-person match at any threshold. A miss costs one more frame (~0.3 s).
- **Learning from sign-ins** (`auth.adaptive`, Face ID-style template augmentation): after a successful face sign-in
  whose decision score is ≥ `adaptive.min_score` — and whose frame liveness did not doubt, when a liveness model is
  loaded — the aligned crop + embeddings are stored as a sample with `source = 'sign_in'`
  (`FaceService.learn_from_sign_in`). Each person keeps at most `max_per_person` (3) learned samples, each for at most
  `max_age_days` (30); older/excess ones are pruned in the same call. Learned samples count as templates for
  matching, but not toward `enrollment.max_samples_per_person`, the People `sample_count`, or the automatic profile
  photo. The success audit entry says `learned`. A failure to learn is logged and never fails the sign-in.
  Why the limits: unsupervised template updates can be poisoned gradually (Garofalo et al., 2019); a high score bar,
  a small cap and expiry keep operator-enrolled photos dominant.
- **Roles**: `admin` may manage users, only from a password session; `staff` uses the whole console.
- **First start**: with no users, creates `admin` with a random password in `data/initial_admin_credentials.txt`
  (mode 0600).

## Quality checks (`quality.py`, thresholds in `auth.quality`)
`one_face` · `face_size` (width fraction and px) · `centered` · `sharpness` · `brightness` · `frontal` (yaw from nose
vs eye midpoint) · `level` (eye-line roll) · `detector_confidence`. Heuristics for a 640×480 webcam — tune per camera.

## CLI — users
```bash
facegate user list
facegate user add <username> [--name] [--role admin|staff] [--person-id ID | --employee-id EMP] [--password]
facegate user link <username> (--person-id ID | --employee-id EMP | --unlink)
facegate user passwd <username> [--password]
facegate user remove <username>          # refuses to remove the last admin
```
Omit `--password` to be prompted (keeps it out of shell history). Needs only the database, not the models.
