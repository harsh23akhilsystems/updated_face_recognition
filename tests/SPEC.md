# Spec — `tests/` (test strategy)

Run with `make test`. No model weights or network are needed, and `data/` is never touched.

## Files
| File | Tests |
|---|---|
| `conftest.py` | Fixtures: temp config + DB via `FG_CONFIG` / `FG_ROOT`; `FakeDetector`, `FakeRecognizer`, `FakePipeline`; `face_image()`, `prototype()`; `signed_in_client()` (test config uses cheap PBKDF2 and `min_sharpness: 0` because fake images are flat grey) |
| `test_vision.py` | Alignment maths, SCRFD and YuNet decoders, NMS, `l2_normalize`; SFace-vs-OpenCV parity and real-model smoke tests (skipped without model files) |
| `test_service.py` | Enrollment rules, identification, all modes, margin, inactive people, cooldown, verify, settings persistence, cascade delete, ROC maths |
| `test_insights.py` | `Metrics` window/merge/resources, `matcher.explain` wording, `/insights` after a recognition, sign-in decisions explained, `sign_in_curves` counts |
| `test_api.py` | Every endpoint and error code (404, 409, 413/422, 503) through FastAPI's TestClient (signed in) |
| `test_auth.py` | Route protection, public health, first-start admin file, password sign-in/lockout/logout, quality checks, face sign-in (match, unknown, unlinked, framing, lockout, liveness, models missing), unlink on person delete, user admin + role rules |

## How the fakes work
Synthetic images encode identity in pixel `[0, 0]` = `(identity, variant, n_faces)`; identity 0 means "no face".
`FakePipeline.analyze` returns faces whose embeddings are the identity's random-but-fixed prototype plus small
noise per variant, so same-identity photos score ≈ 0.95 and different identities ≈ 0. The second face in a
multi-face image is a different identity. Use **PNG** in API tests — JPEG would blur the encoding pixel.

## Real-model smoke test
`test_real_models_smoke` runs only when the configured detector file (`detector.file`) exists: a blank image yields no
faces, and every loaded recognizer returns unit-norm vectors of its own size (512-d, or 128-d for SFace). It checks
wiring, not accuracy — accuracy is measured with `make evaluate` (see `src/facegate/SPEC.md`).
`test_sface_matches_opencv_reference` (needs the SFace file) pins SFace preprocessing to OpenCV's `FaceRecognizerSF`.
`test_yunet_grid_decode` checks the YuNet decode with a fake session (no model file needed).

## Rules
- Keep tests independent of real weights; add fake behaviour to `conftest.py` instead.
- Every new business rule in `service.py` or `matcher.py` gets a test in `test_service.py`; every new endpoint
  gets one in `test_api.py`.
- `make test` and `make lint` must pass before finishing a change.
