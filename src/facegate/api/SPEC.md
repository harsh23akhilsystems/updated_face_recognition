# Spec — `api/` (REST API and console hosting)

## Files
| File | Responsibility |
|---|---|
| `main.py` | `create_app()`, `/api/v1` endpoints, `require_ready`, `/login` page, console at `/` (redirects to `/login` when signed out), asset revalidation; creates `AuthService` + first-start admin in `lifespan` |
| `auth_routes.py` | `/auth/*`: password + face sign-in, quality check, logout, `me`, face status, user admin, login events |
| `deps.py` | Shared dependencies: `get_service`, `get_auth`, `read_image`, `client_id`, `current_session`, `admin_session` |
| `schemas.py` | JSON bodies: `PersonCreate`, `PersonUpdate`, `RuntimeSettingsPatch` |

## Rules
- Base path `/api/v1`. Interactive docs at `/docs`.
- **Every `/api/v1` route except `/health` needs a session** (HttpOnly `fg_session` cookie, SameSite=Lax) → 401
  otherwise. `/health` is public but, signed out, returns only `{status, ready, version, app, signed_in: false}`.
- The API never runs inference directly — it calls `FaceService`. Inference handlers are sync `def` so FastAPI runs
  them in its threadpool.
- Images are `multipart/form-data` (JPEG/PNG/WebP/BMP, ≤ `api.max_upload_mb`).
- Errors: `{"detail": "<human-readable message>"}` — the console shows it verbatim.
- `/assets/*` is served with `Cache-Control: no-cache` (no build step / hashed names).

| Status | Meaning |
|---|---|
| 401 | not signed in; bad credentials; face not recognised / liveness failed |
| 403 | admin-only route; admin route from a face session; face sign-in turned off |
| 404 | person / sample / thumbnail / user not found |
| 409 | duplicate `employee_id` (message names the person who has it) |
| 413 | upload too large |
| 422 | invalid body, undecodable image, no face (verify), unknown mode, face sign-in framing problem (advice in `detail`), invalid user data |
| 429 | sign-in locked: ≥ `max_failed_per_user` password failures for the username, or ≥ `max_failed_face_per_client` face failures from the IP, within `lock_window_minutes` |
| 503 | required models not loaded — message lists the missing files |

## System
| Method | Path | Notes |
|---|---|---|
| GET | `/health` | `status` ok/degraded, `ready`, `models[]` {name, role, file, loaded, enabled, error, providers}, `mode`, counts, `app`, `organisation`, `version` |
| GET | `/stats` | people, active_people, samples, people_without_samples, events_today{status:n}, recognised_today, hourly_today{hour:n} (UTC) |
| GET | `/settings` | mode, effective_mode, fusion_threshold, margin, thresholds{model}, log_recognitions, cooldown_seconds, available_models |
| PUT | `/settings` | partial update of the same keys; persisted to `paths.runtime_settings` |
| GET | `/insights` | `latency{key:{p50,p95,mean,last,window,count}}`, `resources`, `decisions{sign_in,recognize:[…]}`, `setup`, `models[status + licence/architecture/file_mb]`, `benchmark` (last report or null), `benchmark_path` |
| POST | `/admin/reembed` | recompute all embeddings from stored crops → {samples, models} |

## Inference
| Method | Path | Form fields | Response |
|---|---|---|---|
| POST | `/detect` | `image`, `size?` (96–1280: smaller detector input, faster for close faces) | `{width, height, faces:[{bbox, det_score, landmarks, sharpness, face_sharpness, pose:{yaw, pitch}}]}` (no embeddings; `face_sharpness` = inner-face blur score at 224 px) |
| POST | `/recognize` | `image`, `mode?`, `source?` (≤ 32 chars, default `upload`), `log_events?` (bool; default from settings) | `{width, height, mode, elapsed_ms, faces:[…face, status, score, threshold, per_model, runner_up_score, person}]}` |
| POST | `/verify` | `image_a`, `image_b` | `{mode, match, fused_score, fusion_threshold, per_model:{m:{score, threshold, match}}, face_a, face_b}` |

`person` = `{id, name, employee_id, department, cover_sample_id}` or `null`. `status` ∈ `match | uncertain | unknown`.

## People
| Method | Path | Body | Notes |
|---|---|---|---|
| GET | `/people?q=` | | search name / employee_id / department; includes `sample_count`, `cover_sample_id` |
| POST | `/people` | `{name, employee_id?, department?, notes?}` | 201 |
| GET | `/people/{id}` | | + `samples[]` {id, det_score, sharpness, face_px, yaw, pitch, has_thumb, models[], created_at} |
| PATCH | `/people/{id}` | any of name, employee_id, department, notes, active, profile_sample_id | inactive people are never matched; `profile_sample_id` must be one of the person's samples (422) — `null` = automatic (most frontal) |
| DELETE | `/people/{id}` | | 204; cascades samples + embeddings; events kept with `person_id = NULL` |
| GET | `/enrollment/guide` | | guided-capture config: `steps[]` {key, prompt, hint, yaw, pitch}, `phase_prompts{hint}`, `voice`, `capture_max_side`, `detect_size`, `best_window_ms`, `max_motion`, `still_diff`, `scan_frame_side`, `scan_fps`, `phase_ms`, `retake_phase_ms`, `max_scan_ms`, `relax_factor`, `guide_style`, `animations{intro, success}`, `intro_ms`, `max_center_offset`, `auto_submit`, `auto_start_for_new_person`, plus `min_face_px`, `min_det_score`, `min_sharpness`, `max_samples_per_person` |
| POST | `/people/{id}/samples` | `images` (repeatable; results returned in upload order) | `{accepted, results:[{filename, accepted, sample_id, reason, warnings, det_score, sharpness, face_px, duplicate_of}], person}` |
| POST | `/people/{id}/samples/check` | `images` (repeatable) | **dry run** of enroll: same gates and response shape, nothing stored (guided capture checks its chosen photos with it) |
| POST | `/people/{id}/duplicate-check` | `image` | `{face_found, duplicate_of}` — `duplicate_of` = `{id, name, employee_id, department, cover_sample_id, score}` of a *different* person matching at ≥ `duplicate_threshold`, else `null` |
| DELETE | `/people/{id}/samples/{sid}` | | 204 |
| GET | `/samples/{sid}/thumb` | | `image/jpeg` 112×112 aligned crop |

## Events
| Method | Path | Notes |
|---|---|---|
| GET | `/events?limit=50&status=&person_id=&since=` | newest first; `limit` ≤ 500; `since` ISO-8601 UTC |
| GET | `/events/{id}/thumb` | aligned crop at event time |

## Example
```bash
curl -s -F image=@door.jpg -F mode=strict -F source=door-1 localhost:8100/api/v1/recognize | jq '.faces[] | {status, name: .person.name, score}'
```

## Sign-in (`/auth`, no `/api/v1` prefix)
| Method | Path | Access | Body | Notes |
|---|---|---|---|---|
| POST | `/auth/login` | public | `{username, password}` | sets the session cookie → `{user, method: "password"}` |
| POST | `/auth/face` | public | multipart `image` | one camera frame: detect → quality (422 `{detail, quality}` with the face box; no recognition run) → embed → liveness → match in `auth.face_mode` → linked active user → `{user, method: "face", score}` |
| POST | `/auth/quality` | public | multipart `image` | `{ok, issues[], advice[], checks[], face:{box:[x,y,w,h] relative, score}, faces_found, image_size}`; nothing stored (the login page now gets this from `/auth/face`'s 422) |
| GET | `/auth/face/status` | public | | `{available, any_enrolled, liveness}` — no user data |
| POST | `/auth/logout` | any | | ends the session, clears the cookie |
| GET | `/auth/me` | session | | `{user, method, face}` |
| GET | `/auth/events?limit=` | admin | | login audit log, newest first |
| GET / POST | `/auth/users` | admin | `{username, password, display_name?, role?, person_id?}` | 201; 422 on duplicate username, short password, unknown or already-linked person |
| PATCH | `/auth/users/{id}` | admin | any of `display_name, role, person_id ("" unlinks), password` | password change ends that user's sessions; 409 demoting the last admin |
| DELETE | `/auth/users/{id}` | admin | | 204; soft delete (audit trail kept), sessions ended; 409 on yourself |

`user` = `{id, username, display_name, role, person_id, face_login, created_at}` (`GET /auth/users` adds `person_name`).
The People page uses these routes to create a person's login at registration time. "admin" = role `admin` **and** a
password session. Face-sign-in framing failures (422) are neither logged nor counted towards lockout (the camera
sends frames continuously).

## Sign-in switch
`auth.enabled: false` makes `session_of` (deps.py) return the first active admin with a `password` session for every
request, so all guarded routes, user management included, work without signing in and `/` never redirects to `/login`.

## Who may do what
- **Admins only** (`AdminRole` in deps.py, password *or* face session): add/edit/delete people, enroll or delete samples,
  sample checks, `PUT /settings`, `/admin/reembed`. Staff get 403 and the console hides those controls.
- **Admins with a password session** (`AdminSession`): sign-in account management under `/auth/users`, and
  `POST /people` with `make_admin: true` (adds the person plus a face-only admin login, returned as `login`).
- **Face sign-in is open to every enrolled, active person.** If the matched person has no active login, the first face
  sign-in creates a `staff` account linked to them (username from the name, random password nobody knows, so face-only
  until an admin sets one). To block someone, mark the person inactive; removing the login only unlinks it.
