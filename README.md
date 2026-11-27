# FaceGate

**Workplace face recognition** — face detection plus two recognition models fused for accuracy. The default set is
commercially usable: **YuNet** (detector, MIT) with **SFace** and **AuraFace** (recognizers, Apache-2.0). The
research-only InsightFace set (**SCRFD** + **ArcFace**, optionally **AdaFace**) is still supported. Served by FastAPI, with a clean web console for live camera recognition, staff enrollment,
1:1 verification and an activity log.

```
camera / photo ─▶ YuNet (boxes + 5 landmarks) ─▶ 5-point alignment (112×112)
                                                   ├─▶ SFace (MobileFaceNet) ─▶ 128-d ┐
                                                   └─▶ AuraFace R100         ─▶ 512-d ┴─▶ gallery match (fusion / strict) ─▶ name or "unknown"
```

| | |
|---|---|
| **Detection** | YuNet (`face_detection_yunet_2026may.onnx`, MIT) or SCRFD-10GF (`det_10g.onnx`, research-only); 320×320 letterbox (configurable; 640×640 for small or distant faces), 5-point landmarks |
| **Recognition** | SFace (`face_recognition_sface_2021dec.onnx`) + AuraFace v1 R100 (`auraface_v1_r100.onnx`), both Apache-2.0; or research-only ArcFace R50 (`w600k_r50.onnx`) + AdaFace IR-101 (`adaface_ir101_webface12m.onnx`) |
| **Matching** | Cosine similarity: `fusion` (default), `strict`, or any single loaded model (`sface`, `auraface`, `arcface`, `adaface`); open-set with an uncertainty margin |
| **Runtime** | ONNX Runtime (CPU or CUDA) — no PyTorch at serving time |
| **Storage** | MongoDB: people, aligned face thumbnails, embeddings, events, logins. No raw photos are kept |
| **UI** | No-build vanilla JS console, light/dark, keyboard-accessible |

---

## Quick start

```bash
make install            # .venv (Python 3.12, via uv) + deps
make models-commercial  # YuNet + SFace + AuraFace (~300 MB, SHA-256 checked) — the default config uses these
# research-only alternative: `make models` (SCRFD + ArcFace) and set detector/recognizers in configs/config.yaml;
# AdaFace: see "AdaFace" below
make mongo              # MongoDB 7 in Docker on localhost:27017 (or point database.uri / FG_MONGO_URI at yours)
make serve              # http://localhost:8100  ·  API docs at /docs
```

On first start the server creates the user **`admin`** and writes its random password to
`data/initial_admin_credentials.txt` (owner-only). Open http://localhost:8100 → you land on **/login** → sign in,
then delete that file and create real accounts with `facegate user add` (see **Sign-in** below).

Upgrading from the SQLite version? `make mongo && make migrate-mongo` copies `data/facegate.db` (people, photos,
embeddings, activity, logins and passwords) into MongoDB; the SQLite file is kept as a backup.

Then in the console: **People → Add person → Continue**: a voice-guided face scan opens the camera, you turn your
head slowly and the best photo for every angle is picked and saved automatically (or upload 3–5 photos), then open **Live recognition**.

> Webcam access requires `http://localhost` or HTTPS. To use cameras on other machines, put FaceGate behind a
> TLS reverse proxy (see `SECURITY.md`).

### AdaFace

AdaFace publishes PyTorch checkpoints, not ONNX. Download one from the
[official repo](https://github.com/mk-minchul/AdaFace#pretrained-models) (recommended:
`adaface_ir101_webface12m.ckpt`), then:

```bash
make install-export                                   # adds torch (CPU) + onnx
make adaface ADAFACE_CKPT=~/Downloads/adaface_ir101_webface12m.ckpt ADAFACE_ARCH=ir_101
```

The exporter rebuilds the IR backbone, loads the weights with `strict=True` (so an architecture mismatch fails
loudly), exports ONNX and checks PyTorch/ONNX parity. For IR-50 checkpoints use `ADAFACE_ARCH=ir_50`.
If you already have your own AdaFace ONNX, drop it in `models/` and set `recognizers.adaface.file`.

If a model is missing the server still starts; the console shows exactly which file is needed, and matching
falls back to the available model.

**Switching model sets** changes the embeddings: after editing `detector` / `recognizers` in `configs/config.yaml`,
run `facegate reembed` (recomputes every enrolled person from their stored aligned crops — no new photos needed), then
recalibrate thresholds (`make evaluate`).

---

## Using it

| Page | What it does |
|---|---|
| **Overview** | KPIs, model health, today's activity by hour, latest recognitions |
| **Live recognition** | Webcam stream (or photo upload) with boxes, names, and per-model score meters |
| **People** | Add/edit/deactivate/delete staff; enroll by upload or webcam with instant per-photo quality feedback |
| **Verify 1:1** | Are these two photos the same person? Both models' scores vs thresholds. Nothing is stored |
| **Activity log** | Every recognition (with cooldown), filter by status, CSV export |
| **Model insights** | Which model is best by speed, memory, accuracy, sign-in safety and licence; where the time goes per request; server CPU/RAM; and *why* each recent sign-in or recognition was accepted or refused (every model's score vs its bar). Fill the comparison with `make benchmark DATA=labelled_faces/` |
| **Settings** | Matching mode, thresholds, uncertainty margin, logging — applied live, persisted to `data/settings.json` |

### Sign-in

The console and every `/api/v1` route (except `/health`) need a signed-in session. The login page (`/login`) offers:

- **Password** — an admin creates logins on the **People** page (Add person → *Login*, or a person's
  *Sign-in account* section), or with the CLI / admin API (`/auth/users`).
- **Face** — for users whose account is *linked* to their person in the gallery. It uses the same detector and
  recognition models and the same enrolled photos as recognition, matched in `auth.face_mode` (`strict` by default). The
  camera view guides the user (scan animation, "move closer", "too dark", …) and only submits a frame once it passes
  the quality checks. An optional MiniFAS liveness model (`auth.liveness`) rejects photos and screens.

```bash
facegate user add alice --name "Alice Rao" --employee-id E104    # prompts for the password; links face sign-in
facegate user add ops-lead --role admin                          # admin = may manage users (password session only)
facegate user link bob --employee-id E221                        # enable face sign-in for an existing user
facegate user link bob --unlink
facegate user passwd alice                                       # also ends alice's sessions
facegate user list
facegate user remove bob
```

Settings live under `auth:` in `configs/config.yaml` (session length, lockout, `cookie_secure` for HTTPS, quality
thresholds, liveness). Behind HTTPS set `auth.cookie_secure: true`.

### CLI

```bash
.venv/bin/facegate status                         # models + gallery
.venv/bin/facegate enroll-dir staff_photos/       # staff_photos/<Full Name>[__EMPID]/*.jpg
.venv/bin/facegate identify photo.jpg --mode strict
.venv/bin/facegate verify a.jpg b.jpg
make evaluate DATA=path/to/labelled_faces         # threshold calibration report → reports/evaluation.json
make benchmark DATA=path/to/labelled_faces        # every model: speed, RAM, accuracy, sign-in sim → Model insights
```

### Choosing thresholds

Defaults (SFace 0.42, AuraFace 0.36, fusion 0.36) are each model's 1-in-10,000 false-accept point on LFW — a
starting point measured on clear, high-quality photos. **Calibrate on your own people and cameras**: collect a folder `root/<person>/*.jpg` (≥ 20 people, ≥ 3 images
each, captured with the real camera) and run `make evaluate DATA=root`. The report gives AUC, EER, TAR@FAR and a
recommended threshold for every loaded model and fusion. Details: `src/facegate/gallery/SPEC.md` and `src/facegate/SPEC.md` → Evaluation.

---

## Project layout

```
configs/config.yaml          every tunable (paths, thresholds, quality gates, providers)
src/facegate/
  config.py                  typed settings (pydantic) — FG_CONFIG / FG_ROOT overrides
  vision/                    detector.py (SCRFD) · yunet.py · align.py · recognizer.py (SFace/AuraFace/ArcFace/AdaFace) · pipeline.py
  gallery/                   store.py (MongoDB) · matcher.py (1:N, fusion/strict, margin)
  service.py                 business rules: enrollment gates, duplicates, events, runtime settings
  evaluation.py              ROC / EER / TAR@FAR threshold calibration
  auth.py                    sign-in: users, sessions, audit log, password + face sign-in, lockout
  quality.py                 live-camera framing/lighting checks for face sign-in
  api/                       FastAPI app (REST under /api/v1, sign-in under /auth, login page at /login, console at /)
  cli.py                     facegate <command>
frontend/                    index.html (console) · login.html (sign-in) + assets/{css,js/pages,img} — no build
scripts/                     download_models.py · export_adaface_onnx.py · migrate_sqlite_to_mongo.py
tests/                       fake-pipeline unit/API tests + real-model smoke test (auto-skips without weights)
.claude/skills/              task playbooks for Claude Code
ARCHITECTURE.md · PRODUCT_SPEC.md · SECURITY.md      project-wide docs
*/SPEC.md                    each code folder documents itself (see the spec map in PRODUCT_SPEC.md)
```

## Troubleshooting

### Camera: "could not be opened" / "in use by another application" (Linux laptops)
If no app is using the camera (`fuser -v /dev/video0` prints nothing) but it still fails, check whether the camera
keeps dropping off USB: `journalctl -k -b | grep -c "USB disconnect"`. Some integrated webcams (e.g. Luxvisions
30c9:0014 in ThinkPad L14) fail to wake from **USB autosuspend**. Turn autosuspend off for that camera:

```bash
lsusb | grep -i camera                       # note ID vvvv:pppp and find its port: grep -l pppp /sys/bus/usb/devices/*/idProduct
echo 'ACTION=="add", SUBSYSTEM=="usb", ATTR{idVendor}=="30c9", ATTR{idProduct}=="0014", ATTR{power/control}="on"' \
  | sudo tee /etc/udev/rules.d/50-camera-no-autosuspend.rules
sudo udevadm control --reload && sudo udevadm trigger --subsystem-match=usb --attr-match=idVendor=30c9
```

## Development

```bash
make dev      # auto-reload
make test     # pytest (no weights needed; real-model smoke test runs if models/ is populated)
make lint     # ruff
make format
```

Read `CLAUDE.md` for conventions and `ARCHITECTURE.md` for the design.

## Licences — read before deploying

FaceGate's code is yours. The default model set is commercially licensed — YuNet (MIT), SFace and AuraFace
(Apache-2.0) — but none of the three names its training data, so have counsel review before shipping
(`SECURITY.md` → Model licences). The alternative set is **not** commercial: InsightFace's `buffalo_l` (SCRFD,
ArcFace) is released for **non-commercial research use**, and AdaFace weights are trained on datasets
(WebFace4M/12M, MS1MV2) with research-only terms.
Face data is biometric personal data in most jurisdictions — see `SECURITY.md`.
