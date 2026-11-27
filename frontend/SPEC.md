# Spec — `frontend/` (web console)

## Files
| File | Responsibility |
|---|---|
| `index.html` | Shell: sidebar (brand, nav, status pill, signed-in user + Sign out, theme toggle), top bar, content, toast + modal roots |
| `login.html` | Sign-in page (Augastam design): animated backdrop, hero carousel, password form, face sign-in step, success step |
| `assets/css/login.css` | Sign-in styles (`lg-*`); card tokens for light + dark, brand-blue backdrop in both |
| `assets/js/login.js` | Sign-in behaviour: carousel, parallax, password sign-in, camera + quality loop + face sign-in |
| `assets/img/augastam_logo.svg` | Brand logo on the sign-in card |
| `assets/css/styles.css` | Design tokens (light + dark) and every component style |
| `assets/js/app.js` | Router (`ROUTES`), health pill (every 30 s), theme, "models missing" notice |
| `assets/js/api.js` | One function per backend endpoint; `ApiError` with the server's `detail`; any 401 → `/login`; `auth.me/logout` |
| `assets/js/ui.js` | Icons, `esc`, avatars, formatters, toasts, modal/drawer/confirm, `drawFaces`, `meter`, `bindDropzone` |
| `assets/js/charts.js` | Dependency-free SVG charts: `hbars`, `scatter`, `lines` (crosshair) and `tableView` — dataviz rules below |
| `assets/js/camera.js` | `Camera`: start/stop/grab/devices with readable error messages |
| `assets/js/guided.js` | `guidedCapture({name, existing, enroll, checkDuplicate})`: voice-guided face-scan modal (below) |
| `assets/js/guide-styles.js` | Five display-only guide styles (`STYLES`, `createGuide(style, svg) → {update(state)}`) — being compared; delete the losers later |
| `assets/vendor/lottie/` | lottie-web 5.12.2 **light** player (MIT, LICENSE.md alongside; no expressions/`eval`), loaded on demand |
| `assets/anim/` | Lottie JSON played by the scan: `face-scan.json` (intro), `success.json` — original artwork; README explains swapping in free LottieFiles ones |
| `assets/js/pages/*.js` | One module per page (below) |

## Principles
- **Simple first**: one primary action per page; advanced controls (mode, thresholds) are visible but secondary.
- **Explain every rejection**: enrollment and errors show the server's reason verbatim.
- **Status carries text, not only colour**: badges read "Recognised / Uncertain / Unknown / Loaded / Missing"; meters show the number and ✓/✗.
- **Both themes**: all colours come from CSS tokens (`:root` light, dark via `[data-theme=dark]` or OS preference).
- **Accessible**: keyboard reachable (dropzones are `role=button` with Enter/Space), focus rings, `aria-pressed`, `role=status/alert` toasts, reduced motion respected.
- **Safe**: all user data passes through `esc()` before entering HTML.
- **No build, no CDN**: vanilla ES modules; works on an offline intranet.

## Shell
The sidebar footer shows the signed-in user (initial, name, role and how they signed in) with a **Sign out** button.
Below 900 px the sidebar becomes an off-canvas drawer with a menu button.
Status pill: `Ready · N recognizers` (green), `Degraded · models missing` (amber), `Offline · server unreachable` (red).
Pages flagged `needsModels` show a notice listing missing model files and the command to fix it.

## Pages
| Route | File | Content |
|---|---|---|
| `#/overview` | `overview.js` | 4 KPI cards · hourly activity bars (UTC) · recent recognitions · model status (role, file, provider, Loaded/Missing/Disabled, error) · quick actions |
| `#/live` | `live.js` | Camera/Photo toggle · camera picker · Start/Stop · Log-activity, **Show unknown** (off: only recognised staff get a box / list entry) and Mirror switches · stage with box + label overlay and LIVE/fps HUD · matching-mode control (fusion/strict disabled with < 2 models; single-model buttons shown only for loaded models) · "In frame" panel with per-model meters |
| `#/people` | `people.js` | Search · Add person (modal with optional **Login**: username, password, role → person drawer, which starts **guided capture**) · card grid (key badge = has a login) · **drawer**: Guided capture button, Upload or Webcam capture, samples grid with ★ Profile badge, a **Learned** badge on samples added from confident face sign-ins (`source = sign_in`; excluded from the guided-capture limit count) and hover ★ "Set as profile photo" (with camera picker), per-photo results, delete, **Sign-in account** (create login, or link an existing unlinked login / reset password / remove login; admins with a password session only), details form, Active switch, Delete (also removes the login) with confirmation |
| `#/verify` | `verify.js` | Two dropzones with previews and face boxes · Compare · verdict banner · meters per model + fusion |
| `#/activity` | `activity.js` | Status filter · Refresh · Export CSV · events table; auto-refresh 15 s |
| `#/insights` | `insights.js` | **Model insights** (`GET /insights`, live parts refreshed every 4 s, previous render kept while refetching): KPI row (face sign-in time, recognition per frame, server RAM, server CPU) · active setup chips · **best model by perspective** (fastest, lightest, most accurate, safest for sign-in at the current bar, best you may ship) · *where the time goes* (live median per stage, hbars) · *memory per model* (benchmark) · *speed vs accuracy* scatter (log time per face × TAR at FAR 1e-3) · all-models table (licence badge, status, architecture, file, RAM, time, AUC, EER, TAR@1e-3/1e-4) · *why the sign-in threshold is X* (genuine vs strangers accepted across thresholds, small multiples with a marker at `auth.face_threshold`) · *recent sign-ins / recognitions — why* (outcome badge, repeats, ms, one-sentence reason, per-model meters vs thresholds) · how to refresh the benchmark. Empty states explain how to get each part |
| `#/settings` | `settings.js` | Mode cards (single-model cards only for loaded models, or the saved mode) · threshold sliders (loaded models only; hidden ones keep their values) (models, fusion, margin) · logging switch + cooldown · Save / Discard |

## Live camera
- **States** shown on the stage placeholder: off (big **Start camera** button) → starting (spinner + "click Allow") →
  live, or error (message stays on the stage with **Try again**, plus a toast).
- If camera permission was already granted (`navigator.permissions`), the camera starts automatically.
- Loop: one request in flight; frames downscaled to ≤ 960 px longer side, JPEG q 0.85; 60 ms pause between requests.
- Overlay mapped through `object-fit: contain`; labels drawn un-mirrored when the video is mirrored.
- Leaving the page or stopping aborts the in-flight request and releases the device.
- The last camera used (any page) is remembered in `localStorage` (`fg-camera`) and opened by default everywhere,
  so People → Webcam uses the same device as Live (e.g. a phone camera) instead of the OS default.
- Webcams work only on `localhost` or HTTPS. Linux USB-camera failures: README → Troubleshooting → Camera.

## Guided capture (`guided.js`)
- Opens automatically after **Add person → Continue** (if `enrollment.guided.auto_start_for_new_person`), or from the
  drawer's **Guided capture** button. Config comes from `GET /enrollment/guide`.
- Mirrored video inside a circle; one ring segment per pose. Active segment pulses, captured ones fill, a thin inner
  arc shows hold progress. A text prompt + arrow says what to do ("Turn a little more to your left", "Move a little
  closer", "Good — a little slower"); step chips below read ✓ / ● / pending so state never relies on colour alone.
- **Video scan, no holding still.** One phase per direction (center → left → right → up → down), each announced by
  voice (browser speech synthesis, `phase_prompts`; 🔊/🔇 toggle remembered in `localStorage` `fg-voice`) and on screen
  with an arrow, plus live coaching ("Keep turning to your left", "Move a little slower", "Move a little closer").
- Loop (at most `scan_fps` frames/s — faster would analyse the same camera frame twice, and a repeated frame looks
  perfectly still): `Camera.grabScan` snapshots the video (ImageBitmap) and sends a small JPEG (≤ `scan_frame_side`,
  q 0.8) to `POST /detect` with `size=detect_size` (~10–20 ms) → framing and quality gates (centre, `min_face_px`
  judged at the *saved photo's* resolution, `min_det_score`, `min_sharpness`) → **motion gate**: head movement since
  the previous frame (pose change or box shift / face size, per 100 ms, averaged over 2 frame-pairs) must be ≤
  `max_motion` (0.12 — a slow turn passes, only fast blur-prone motion is skipped and the person sees "Good — a little
  slower") → the frame goes to the **one** unsaved step it fits
  best (closest to the range middle; "front" must also be level once the baseline exists, so tilted frames cannot
  win it) and replaces that step's frame if its quality is higher: det score × (sharpness ÷ sharpest frame seen)² ×
  closeness to range middle × centring × stillness. Only when a frame becomes an angle's best is its snapshot encoded
  as the full-resolution photo (≤ `capture_max_side`, q 0.92); everything waits for those encodes before checking or
  saving. Relative sharpness matters: absolute Laplacian values vary
  400–1000 between cameras/faces, so a fixed cap would rate every frame equally sharp.
- **Clarity signals.** Sharpness = `face_sharpness` from `/detect` (Laplacian of the *inner face* on a 224 px aligned
  crop — background edges such as ceiling lights made blurred faces score high on the old whole-crop measure).
  Stillness = change of a 32×32 grey face thumbnail between consecutive frames (`Camera.frame` canvas), per 100 ms:
  quality × 1/(1+(diff/`still_diff`)²), and frames above 3×`still_diff` are not used ("Good — a little slower").
  The camera asks for 30 fps (≈ 33 ms exposure cap) to limit motion blur.
- **Timed video tour.** Each direction gets up to `phase_ms` (5 s; the inner arc shows its time) and ends early
  `best_window_ms` after all its angles have a frame. Directions already completed on the way are skipped. The badge
  shows elapsed / limit (`SCANNING 0:12 / 2:00`); the scan stops as soon as every angle passes the check, and never
  runs past `max_scan_ms` (2 min) — then the photos captured so far are saved.
  The best frontal frame sets the yaw *and* pitch baseline for every other angle (`poseFor` in `guided.js`). No video
  file is kept. Angles still missing afterwards go to the automatic retakes below (no "Retaking" for an angle the
  operator skipped).
- **Skip this angle** ends the current phase and allows the scan to finish with that angle missing.
- **Animation.** Beside the prompt an animated cartoon head (`head-demo.js`, SVG + CSS keyframes `.hd-*`, theme
  tokens) keeps acting out the current direction — turns left/right with the far ear hiding, chin up/down, a calm
  blink for "look straight" — with chevrons pointing the way. While scanning a soft light sweeps the circle
  (`.capture-ring.scanning`), and each newly captured angle flashes the video and floats a "✓ Left" badge
  (`#g-pop`). `prefers-reduced-motion` shows the head's target pose still and drops the sweeps/pops.
- **Automatic retakes.** When the scan ends, the chosen photos go to `POST /people/{id}/samples/check` (dry-run
  enroll — the in-scan check uses a smaller detector input and can be more lenient, e.g. side-angle confidence).
  Any rejected — or, after the tour, missing — angle is dropped and **scanned again in the same window** (camera stays on, same guide style). For
  each direction being retaken a **retake coach** covers the video for 1.6 s (`RETAKE_DEMO_MS`): the big animated
  head acting out that direction, "Turn to your left again", and why in plain words ("The left photo was blurry —
  move slowly" / "wasn't clear — face the light…" / "was too far away…" / "was missed — move slowly"), also spoken.
  Frames are ignored while it plays; then that direction gets `retake_phase_ms` (6 s), accepting a shallower angle
  (inner range edge × `relax_factor`) and judging motion from the image only. Rounds repeat until every angle passes
  or `max_scan_ms` is reached; then whatever was captured is saved and **Scan missing angles (N)** is offered. Only when every
  angle passes are the photos frozen, celebrated and enrolled. If the save itself still rejects an angle, it is retaken
  the same way. After 3 failed tries for an angle the panel suggests checking the light or **Skip this angle**.
  Photo-limit rejections are not retaken (another photo cannot fix them).
- **Guide style picker** (under the title; remembered in `localStorage` `fg-guide-style`, default
  `enrollment.guided.guide_style`): five interchangeable, display-only styles in `guide-styles.js`, all fed the same
  per-frame state `{target, you, hit, over, holdFrac, captured{hint: share}, hint, landmarks}` so capture behaviour is
  identical: **1 Dot** (below) · **2 Hold ring** (dot + ring around the target that fills while in position and still,
  over `best_window_ms`) · **3 Face ID** (60 ticks inside the circle: target sector pulses, ticks light in the live face
  direction, captured directions turn green and widen with progress) · **4 Avatar** (mini head in the corner copying the
  live pose + big chevrons at the circle edge pointing from current pose to target, ✓ at the target when reached) ·
  **5 Face points** (the 5 detector landmarks mapped onto the mirrored cover-fit video and joined, a sweeping scan
  line, and a glowing edge arc toward the target; full soft ring during "look straight").
- **Photo strip** switch (`fg-guide-strip`, on by default): seven round slots replace the step chips; each captured
  angle's photo pops in (object URLs, revoked on replace/close), empty slots show the direction arrow.
- **Follow-the-dot guide** (style 1, SVG over the video): a target dot at the middle of the next missing angle's yaw/pitch range,
  a white "you" dot at the live head pose (mirrored: +yaw → screen left, +pitch → down; yaw/0.6 and pitch/0.2 map to
  the circle's edge), a dashed line and three pulsing chevrons pointing from you to the target. Target turns green with
  a ✓ when inside the range and shakes when overshot. A soft Web-Audio click plays per captured angle; the 🔊/🔇 toggle
  mutes voice and click together.
- **Animations** (`enrollment.guided.animations`, Lottie): `intro` loops over the circle for `intro_ms` once per
  browser session (sessionStorage `fg-intro`) with "Turn your head slowly, like this"; `success` plays in the circle
  when all angles are captured, with a green sweep around the ring. Missing files, a missing player or
  `prefers-reduced-motion` fall back to no intro / the static check mark.
- When every pose is done the ring and circle turn green with a check mark and (if `auto_submit`) all photos are
  enrolled in one request. All accepted → spoken "Done", success toast, modal closes. Rejections and unreached angles are
  listed and **Scan missing angles (N)** re-runs only those directions; already-saved frames are never re-sent.
- Warns up front if the person's existing samples + steps would exceed `max_samples_per_person`.
- Cancel / Escape stops the camera and discards un-saved photos.
- **Duplicate person**: when the front phase ends, its best frame is sent (in the background, the scan continues) to
  `POST /people/{id}/duplicate-check`; if the face is already enrolled as someone else, the scan stops and People shows an **Person already enrolled** popup with that person's avatar, name,
  **employee ID**, department and similarity, plus *Open <name>* and (when the new entry has no photos) *Delete new
  entry*. The same popup appears when an upload/webcam/guided enroll result carries `duplicate_of`.

## Charts (`charts.js`, used by Model insights)
Follow the dataviz method: model colours are categorical tokens in a **fixed order** (`--sface`, `--auraface`,
`--fusion`, `--arcface`, `--adaface`; light + dark steps validated with the palette checker — CVD ΔE ≥ 12.6 / 12.8
between the three live series). Models on disk but not in use are drawn in `--text-muted`, so no chart carries more
than three hues. Bars ≤ 22 px with a 4 px rounded data-end and square baseline; 2 px lines; 5 px dots with a 2 px
surface ring; solid hairline grid; axis ticks reach the largest value; values at bar tips, direct labels on scatter
points, a legend for ≥ 2 line series. Every mark has a ≥ 24 px hover/focus target and a tooltip (value first, series
second, `textContent` only); line charts have a crosshair (arrow keys when focused). Every chart has a *Show as table*
view, which is also the relief for the light-mode colours below 3:1 contrast. Charts redraw on resize.

## Page module contract
```js
export const title = '…'; export const subtitle = '…'; export const needsModels = true; // optional
export function render(root, state, actions) { return '<html>'; }    // actions = top-bar slot
export async function mounted(root, state, actions) { return cleanupFn; } // optional cleanup
```
To add a page: create `pages/<name>.js`, register it in `ROUTES` in `app.js`, add a nav link in `index.html`, and
update this spec.

## Sign-in page (`/login`)
- Served only when signed out (`/` redirects here; signed in, `/login` redirects to `/`). Success → `/`.
- **Password step**: show/hide toggle, inline error with the server's message (`role=alert`), spinner while signing in.
- **Automatic start** (like Windows Hello / Face ID): when face sign-in is available and someone is enrolled, the
  face step starts on page load **without a click** if the browser already granted camera access to the site
  (`navigator.permissions`), or if this browser signed in by face before (`localStorage` `fg-face-auto`, set on a
  face success). Otherwise it waits for the button, so no camera prompt appears unasked. Denied permission → never.
- **Face step** (button shown only when `/auth/face/status.available`; explains if no account is linked yet):
  mirrored camera in a 4:3 stage with an oval guide, scanning line + pulsing ring while the camera is live, face
  box (green = good, amber = fix), and a `role=status` line with the server's advice.
  Loop (built for speed): frames (≤ 640 px, JPEG 0.85) go **straight to `/auth/face`**, one request in flight, no
  fixed tick and no "hold still" frames — a well-framed user is signed in on the first frame. 422 → draw the
  returned face box + advice, next frame after 120 ms; 401 → "Hold still…" and the next frame after 350 ms, up to
  5 unrecognised frames (Face ID also allows 5) before falling back to the password; 429 → stop, no retry button. Success shows the tick for 300 ms, then opens the console. Leaving the step or the page releases
  the camera, and responses from a stopped loop are ignored.
- Branding: Augastam logo and hero copy from the original application, nothing added to the card header. No web fonts are fetched (intranet); the font stack falls back to system fonts.
- Theme: same `fg-theme` key as the console, applied before first paint. `prefers-reduced-motion` stops every
  animation and the parallax.
