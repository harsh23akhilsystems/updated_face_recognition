# Security, privacy & licensing spec — FaceGate

Face templates are **biometric personal data** (GDPR Art. 9, India DPDP Act 2023, BIPA in Illinois, and others).
Deploying FaceGate is a legal decision as much as a technical one. This spec lists what the software does and what
the operator must do.

## What the software does
- Stores no raw photos — only the 112×112 aligned crop (optional) and embeddings.
- Deleting a person deletes all their samples and embeddings (cascade); events keep only a denormalised name.
- Event retention purge (`events.retention_days`).
- Verify 1:1 stores nothing.
- Upload size limit; images decoded by OpenCV into pixel arrays only (no EXIF/metadata parsing).
- CORS closed by default (same-origin console).
- **Sign-in required** for the console and every `/api/v1` route except a reduced `/health`: PBKDF2-SHA256
  passwords, server-side sessions (only token hashes stored, HttpOnly + SameSite=Lax cookie, `Secure` via
  `auth.cookie_secure`), lockout after repeated failures (per username / per client IP), and a login audit log
  (`login_events`). User management needs an admin **password** session. First-start admin credentials are written
  owner-only (0600) — delete the file after first sign-in.
- Face sign-in frames are processed in memory; only the outcome and score are logged. Exception: when
  `auth.adaptive` is on (default), a sign-in far above the threshold (`min_score`) stores that frame's **aligned
  112×112 crop and embeddings** as a "Learned" sample of the signed-in person — the same data an enrolled photo
  keeps, never the raw frame. At most 3 per person, deleted after 30 days, visible and deletable on the People page.
  Set `auth.adaptive.enabled: false` if your privacy notice does not cover this.
- All user-supplied text is HTML-escaped in the console.
- Model weights and the database are excluded from git (`.gitignore`).

## What the operator must do before production
1. **Lawful basis & consent** — written notice/consent from every enrolled person; signage where cameras run.
   Offer a non-biometric alternative for attendance where required.
2. **Authentication & transport** — the console has its own sign-in (above), but run it behind a TLS reverse proxy
   (nginx/Caddy/Traefik) and set `auth.cookie_secure: true`; without TLS passwords and session cookies cross the
   network in clear text (TLS is also needed for webcams on non-localhost machines). Lockout counts per client IP —
   behind a proxy every client may appear as the proxy's IP, so configure the proxy to forward the client address
   (uvicorn `--proxy-headers --forwarded-allow-ips`). There is no SSO or MFA yet.
3. **Encrypt at rest** — the face data (photos, embeddings) and accounts are in MongoDB: put its data volume and
   `data/` on encrypted storage. Keep MongoDB bound to localhost (as `make mongo` does) or enable MongoDB
   authentication + TLS and pass credentials via `FG_MONGO_URI`, never in `config.yaml`. Back up with `mongodump`.
4. **Access policy** — who can enroll, who can view the activity log, how long logs are kept.
5. **Data subject requests** — delete via People → Delete person (or `DELETE /api/v1/people/{id}`).
6. **Bias check** — run `make evaluate` on a demographically representative sample of your staff and check
   TAR/FAR per group before relying on the system.
7. **Human in the loop** — do not use `uncertain`/`unknown` results for automated adverse decisions.

## Spoofing
**Recognition** (Live page / `/recognize`) has no liveness check: a printed photo or a phone screen can be
recognised. Do not use it as the sole factor for physical access control; use `strict` mode plus a badge/PIN.

**Sign-in can be switched off** with `auth.enabled: false`: there is no login page and every request acts as the
first admin account, from any machine that can reach the port (the server binds `0.0.0.0`). Use it only for local
single-user work; set it back to `true` (and bind `127.0.0.1` or firewall the port) before anyone else is on the network.

**Who can sign in by face:** every *enrolled, active* person. Their first face sign-in creates a `staff` login
automatically, so enrolling someone is the same as giving them console access, and only admins can enroll. Staff can
view and run recognition but cannot add or change people or settings. To revoke access, mark the person inactive.

**Face sign-in** can use a passive single-frame liveness model (MiniFAS, `auth.liveness`). Put
`face_antispoof_minifas_int8.onnx` (github.com/suriAI/face-antispoof-onnx, Apache-2.0) in `models/`. **If the file
is missing, face sign-in still works without liveness** — the Overview page shows the model as missing and every
face sign-in is logged with `liveness unavailable`. Set `auth.liveness.mode: enforce` *and* install the model, or set
`auth.face_login: false`, before exposing face sign-in where photos of staff are easy to obtain. The publisher's
accuracy (98.2 % on CelebA-Spoof) has not been measured on your cameras; a passive check raises the bar against
photos and screens but not against high-quality attacks. Face sign-in uses its own, stricter threshold
(`auth.face_threshold`, 0.50 fused) than live recognition, because it compares a stranger with everyone enrolled —
see `src/facegate/SPEC.md` → Sign-in for the measurements.

**Learning from sign-ins** is a template-update path, and template updates are a known poisoning target (an
attacker who can repeatedly pass sign-in can try to drift a template toward their own face). Mitigations: only
sign-ins with a decision score ≥ `auth.adaptive.min_score` (well above the sign-in threshold) are learned, never a
frame a loaded liveness model doubts, at most `max_per_person` learned samples that expire, operator-enrolled samples
are never replaced, and every learned update is in the login audit log (`learned`). For high-security deployments
set `auth.adaptive.enabled: false`.

## Model licences
| Model | Source | Licence of weights |
|---|---|---|
| SCRFD `det_10g`, ArcFace `w600k_r50` | InsightFace `buffalo_l` | **Non-commercial research only**; commercial licence available from InsightFace |
| MiniFAS liveness (optional) | github.com/suriAI/face-antispoof-onnx | Apache-2.0 |
| AdaFace IR-101 / IR-50 | github.com/mk-minchul/AdaFace (code MIT) | Weights trained on WebFace4M/12M, MS1MV2 — datasets with **research-only** terms |
| YuNet `face_detection_yunet_2026may` | OpenCV Zoo `models/face_detection_yunet` (Shiqi Yu) | **MIT** (directory LICENSE). Training data not stated in the README |
| SFace `face_recognition_sface_2021dec` | OpenCV Zoo `models/face_recognition_sface` | **Apache-2.0** (directory LICENSE). Training data not stated in the README |
| AuraFace v1 (`glintr100.onnx` → saved as `auraface_v1_r100.onnx`) | huggingface.co/fal/AuraFace-v1 | **Apache-2.0** (repo LICENSE.md). Card: trained on "a commercial dataset … from various sources" — dataset not named |

**Commercial set** (`make models-commercial`): YuNet + SFace + AuraFace — the only weights here whose licences permit
commercial use. Two open points to clear with counsel before shipping: (1) none of the three names its training data,
so the Apache/MIT grant on the *weights* is all you rely on; (2) the AuraFace repo also contains an InsightFace SCRFD
detector and landmark/attribute models with no stated licence — FaceGate does **not** download or use them.
The download script pins each file's SHA-256 (`scripts/download_models.py`) so the shipped weights are the reviewed ones.

Using research-only weights (SCRFD, ArcFace, AdaFace) in a commercial product without a licence is the operator's
legal risk. Options: buy a commercial licence, use the commercial set above, or train on data you have rights to (the
pipeline accepts any 112×112 → D-dim ONNX recognizer and an SCRFD- or YuNet-format detector).
