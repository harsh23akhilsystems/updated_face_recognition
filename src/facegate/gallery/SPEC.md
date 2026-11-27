# Spec — `gallery/` (storage and matching)

Keeps enrolled identities and decides who a face belongs to.

## Files
| File | Responsibility |
|---|---|
| `store.py` | `GalleryStore` — MongoDB: people, samples (with embeddings), events, stats |
| `matcher.py` | `Matcher` — 1:N identification (modes, thresholds, margin); `verify_scores` for 1:1 |

## Database (`store.py`)
MongoDB at `database.uri` (default `mongodb://localhost:27017`, overridable with `FG_MONGO_URI`), database
`database.name` (default `facegate`). `make mongo` starts MongoDB 7 in Docker (bound to 127.0.0.1, data in the
`facegate-mongo` volume). If the server is unreachable at startup (`database.timeout_ms`) `GalleryStore` raises
`DatabaseUnavailable` with the fix in the message. `mongomock://` selects an in-memory fake (tests).

```
people   {_id: hex, name, employee_id (unique when a string), department, notes, active: bool,
          profile_sample_id, created_at, updated_at}
samples  {_id: hex, person_id, det_score, sharpness, face_px, thumb: bytes|null, has_thumb, created_at,
          yaw, pitch, source, embeddings: {<model>: {dim, vector: float32 bytes}}}
events   {_id: int, ts, person_id, name, status, score, mode, source, thumb: bytes|null, has_thumb}
counters {_id: "events"|"users"|"login_events", seq}        -- integer ids (what AUTOINCREMENT gave)
```

- Embeddings live **inside** their sample: adding a sample is one atomic insert (a standalone MongoDB has no
  multi-document transactions) and deleting a sample removes its vectors.
- No foreign keys, so `delete_person` does the cascade itself: deletes the person's samples and sets `person_id`
  to null on their events and user accounts.
- Unique employee ID → `DuplicateError` (API: 409). Name search is a case-insensitive substring match; people are
  sorted by name ignoring case.
- `has_thumb` is stored so lists never load the thumbnail bytes.
- Migrating from the old SQLite file: `make migrate-mongo` (`scripts/migrate_sqlite_to_mongo.py`) copies every
  row with its original ids; `data/facegate.db` is left untouched.
- `samples.source`: NULL/`enroll` = enrolled by an operator; `sign_in` = learned from a confident face sign-in
  (`auth.adaptive`, see `src/facegate/SPEC.md`). `count_samples`, `list_people.sample_count` and the automatic profile
  photo use enrolled samples only; matching uses all. `prune_learned(person, keep, max_age_days)` deletes a person's
  learned samples past the age limit and all but the newest `keep`.
- **Profile photo** (`cover_sample_id` in person rows): `profile_sample_id` if it still exists for that person, else the
  most frontal sample (`|yaw| + |pitch|`, unknown pose last), then best `sharpness × det_score`. Previously "sharpest"
  alone often picked a chin-up shot.
- `yaw`/`pitch` = `vision.align.head_pose` at enrollment. Samples from before are backfilled once at server start
  (`FaceService.backfill_poses`, background thread): landmarks re-detected on the stored crop — the similarity warp
  preserves the pose ratios.
- Timestamps: ISO-8601 UTC, seconds precision.
- `thumb`: 112×112 aligned face crop, JPEG (q 92 samples, q 85 events). Omitted for samples when
  `enrollment.store_thumbnails: false` (then `reembed` cannot regenerate that sample).
- `vector`: L2-normalised float32 bytes, one entry per (sample, model) — adding a model only needs `reembed`.
- `events.name` is denormalised so the log stays readable after a person is deleted.
- Events older than `events.retention_days` are purged at startup.
- An in-memory `version` counter increments on every write; the matcher rebuilds its index lazily.
- Backup: `docker exec facegate-mongo mongodump --db facegate --archive --gzip > facegate.archive.gz`;
  restore with `docker exec -i facegate-mongo mongorestore --archive --gzip --drop < facegate.archive.gz`.

## Matching (`matcher.py`)
For each model, matrix `G (N×D)` of all **active** people's samples (D = 512, or 128 for SFace). Query `q`: `s = G·q` (cosine).
Person score = `max` (default) or `mean` of that person's sample scores (`matching.aggregate`).

| Mode | Decision score | Accept if |
|---|---|---|
| `arcface` / `adaface` / `sface` / `auraface` | that model's person score | ≥ `recognizers.<m>.threshold` |
| `fusion` (default) | mean of all loaded models' person scores | ≥ `matching.fusion_threshold` |
| `strict` | fusion score (reported) | every model picks the **same** person, each ≥ its own threshold |

**Margin (open-set safety):** if the runner-up also clears the threshold and `best − runner_up < matching.margin`,
the result is `uncertain` (best candidate returned but not asserted). Otherwise `match` or `unknown`.

**Fallback (`effective_mode`):** `fusion`/`strict` need ≥ 2 loaded models; a single-model mode needs that model.
Otherwise the first available model's single-model mode is used, and the console shows it.

## Thresholds
Cosine thresholds depend on the dataset and camera. Defaults (0.30) are a conservative start for `buffalo_l`
ArcFace and AdaFace IR-101 on clear images. Calibrate with `make evaluate` (see `src/facegate/SPEC.md` → Evaluation)
and set them in Settings or `configs/config.yaml`.
