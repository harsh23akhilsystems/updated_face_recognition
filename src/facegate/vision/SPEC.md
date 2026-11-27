# Spec — `vision/` (detection, alignment, recognition)

Turns an image into faces with embeddings. Only this folder touches ONNX Runtime.

## Files
| File | Responsibility |
|---|---|
| `detector.py` | `LetterboxDetector` base (letterbox, NMS → clip → largest first) and `SCRFDDetector` — run SCRFD, decode anchors; helpers `distance2bbox`, `distance2kps`, `nms` |
| `yunet.py` | `YuNetDetector` — MIT-licensed detector; run YuNet, decode the per-cell grid (see below) |
| `align.py` | `ARCFACE_TEMPLATE`, `estimate_norm`, `norm_crop` (112×112 warp), `sharpness`, `face_sharpness` (inner face, 224 px — background-proof blur score), `head_pose` (yaw/pitch from landmarks, guidance only) |
| `recognizer.py` | `OnnxRecognizer` base, `ArcFaceRecognizer`, `AdaFaceRecognizer`, `SFaceRecognizer`, `AuraFaceRecognizer`, `RECOGNIZER_TYPES`, `l2_normalize` |
| `pipeline.py` | `FacePipeline` — loads all models (incl. optional liveness, role `liveness` in `ModelStatus`), `analyze()` = detect → align → embed, `detect(img, input_size?)`, `embed(img, faces)`, `check_liveness()`, `warmup()` (one run per model at startup so the first request is not slow); `decode_image`, `encode_jpeg` |
| `liveness.py` | `MiniFASLiveness` — optional passive anti-spoof for face sign-in: 1.5× square crop, 128 px, RGB/255, score = real − spoof logit |
| `onnx_utils.py` | `create_session`, `available_providers` (CUDA → CPU) |
| `types.py` | `Face` dataclass (bbox, score, kps, embeddings, crop, sharpness) |

## Detector — SCRFD
| | |
|---|---|
| File | `det_10g.onnx` (SCRFD-10GF with keypoints, InsightFace `buffalo_l`) |
| Input | fitted inside `detector.input_size` (320×320 in the shipped config; code default 640×640), top-left aligned, zero-padded to a multiple of the max stride; RGB; `(x − 127.5) / 128` |
| Outputs | 9 tensors = 3 strides (8/16/32) × {score, bbox distances, 5-kps offsets}; 2 anchors per location |
| Decode | anchor centres × stride; `distance2bbox`, `distance2kps`; scale back by letterbox ratio |
| Post | score ≥ `score_threshold` (0.5) → NMS IoU `nms_threshold` (0.4) → top `max_faces` → sorted by area (largest first) |
| Also supported | exports with 6/10/15 outputs (layout detected from output count); models without kps are rejected |

## Detector — YuNet (commercially usable)
Selected with `detector.name: yunet` (`vision/yunet.py`, shares letterbox + NMS with SCRFD via `LetterboxDetector`).
| | |
|---|---|
| File | `face_detection_yunet_2026may.onnx` (OpenCV Zoo, MIT, ~230 KB). The `2023mar` export has a fixed 640×640 input and is rejected |
| Input | same letterbox as SCRFD (fitted inside `detector.input_size`, padded to a multiple of 32); **BGR, raw 0–255** (no mean/std) |
| Outputs | `cls_s`, `obj_s`, `bbox_s`, `kps_s` for s = 8/16/32; one anchor per grid cell, row-major |
| Decode | score = √(clip(cls)·clip(obj)); centre = (cell + bbox[0:2])·s; size = exp(bbox[2:4])·s; kps = (cell + offset)·s |
| Landmarks | image-left eye first — same order as SCRFD and the ArcFace template |
| Post | score ≥ `score_threshold` → NMS IoU `nms_threshold` → top `max_faces` → largest first |
| Verified | decode identical to `cv2.FaceDetectorYN` (max box/landmark diff 0.000 px on a 6-face photo); unit-tested with a fake session |

## Alignment
Similarity transform (rotation, uniform scale, translation; `cv2.estimateAffinePartial2D`, LMEDS) from the 5 detected
landmarks to the ArcFace template, warped to 112×112:

```
(38.2946, 51.6963) (73.5318, 51.5014) (56.0252, 71.7366) (41.5493, 92.3655) (70.7299, 92.2041)
```
All four recognizers use this exact warp — keep `align.py` the single source of the template.
Sharpness = variance of Laplacian on the aligned grey crop (used by the enrollment gate).
`FacePipeline.detect(img, quality=True, max_side=None)` also attaches crop + sharpness (no embeddings) — used by `/detect`;
`max_side` shrinks the detector input (guided capture uses 384 ≈ 40 ms vs 120 ms on CPU).
Letterbox: the image is fitted inside `input_size` and padded only to the next multiple of the largest stride
(16:9 → 640×384, not 640×640); SCRFD has dynamic H/W, so results are identical and ~30% faster.
`head_pose(kps)` → `(yaw, pitch)`: nose position along the eye line (×2, ≈ sin yaw; + = nose toward image right, i.e.
the person turned to their left) and between eye and mouth lines, both relative to `ARCFACE_TEMPLATE` (so the template
gives `(0, 0)`). Pitch varies with face shape/camera height — compare against the same person's frontal value.
Used only to guide enrollment capture; never affects matching.

## Recognizers
| | ArcFace | AdaFace | SFace | AuraFace |
|---|---|---|---|---|
| File | `w600k_r50.onnx` | `adaface_ir101_webface12m.onnx` (exported, see `scripts/SPEC.md`) | `face_recognition_sface_2021dec.onnx` | `auraface_v1_r100.onnx` (upstream `glintr100.onnx`) |
| Licence | research-only | research-only | Apache-2.0 | Apache-2.0 |
| Backbone | ResNet-50 (iresnet) | IR-101 (65.2 M params) | MobileFaceNet | ResNet-100 |
| Training data | WebFace600K | WebFace12M | not stated | "commercial dataset", not named |
| Loss | additive angular margin | quality-adaptive margin (feature-norm proxy) | sigmoid-constrained hypersphere | additive angular margin |
| Input | 112×112 **RGB**, `(x − 127.5) / 127.5` | 112×112 **BGR**, `(x/255 − 0.5)/0.5` ≡ `(x − 127.5) / 127.5` | 112×112 **RGB**, raw 0–255 (normalisation is inside the graph); fixed batch 1 | 112×112 **RGB**, `(x − 127.5) / 127.5`; dynamic batch |
| Output | 512-d, L2-normalised by FaceGate | 512-d raw (BN1d output), L2-normalised by FaceGate | **128-d**, L2-normalised by FaceGate | 512-d, L2-normalised by FaceGate |
| Strength | very high accuracy on clear frontal faces | robust to blur, low light, low resolution | very fast; commercially usable; beat AuraFace on LFW (below) | commercially usable; adds an independent second opinion in fusion |

SFace and AuraFace normalisation is fixed in their classes (`SFaceRecognizer`, `AuraFaceRecognizer`), never sniffed from
the graph, so it does not depend on the optional `onnx` package. SFace is pinned to OpenCV's `FaceRecognizerSF`
(max |Δ| 1.8e-6 on identical crops; feeding BGR instead gives 0.12) by `tests/test_vision.py`.
Embeddings are stored per model with their own dimension, so 128-d and 512-d models coexist in one gallery.

### Measured on LFW (2026-11-26)
FaceGate's own pipeline (detector at 320², 5-point alignment, these classes) on LFW folds 1–2: 1,583 images,
600 official genuine pairs, 1,250,180 cross-identity impostor pairs. TAR at a fixed FAR (threshold in brackets):

| Model | FAR 1e-3 | FAR 1e-4 | FAR 1e-5 | ms/face* |
|---|---|---|---|---|
| ArcFace R50 (SCRFD) | 99.7% (0.205) | 99.7% (0.254) | 99.3% (0.306) | 171 |
| SFace (YuNet) | 99.0% (0.369) | 97.2% (0.425) | 96.0% (0.461) | 23 |
| AuraFace (YuNet) | 98.2% (0.292) | 96.0% (0.359) | 89.8% (0.421) | 222 |
| Fusion SFace + AuraFace | 98.8% (0.302) | 98.3% (0.359) | 96.5% (0.402) | ≈245 |

\*Measured while other jobs shared the CPU — compare ratios, not absolutes. YuNet detection 5 ms vs SCRFD 112 ms
at 320² under the same load. AuraFace fed BGR instead of RGB loses 3.7 points at FAR 1e-4 (confirms RGB).
Shipped thresholds are the FAR 1e-4 column. Caveats: 600 genuine pairs (±~0.6 pt), and LFW is clear celebrity
photos — webcam frames score lower, so recalibrate with `make evaluate` on your own staff.

`channel_order: auto` uses the class default above. For ArcFace, if the ONNX graph's first nodes are named
`Sub…`/`_minus…` **and** `Mul…`/`_mul…` (normalisation baked in), raw 0–255 input is fed (same rule as InsightFace).
This check needs the optional `onnx` package and silently falls back to 127.5/127.5 without it.

## Pipeline behaviour
- Missing or broken model file → that model is skipped and reported in `status()` (never a crash).
- `ready` = detector loaded **and** ≥ 1 recognizer loaded.
- All recognizers embed all faces of a frame in one batch.
- One lock serialises inference to keep CPU latency predictable under several camera streams.

## Performance
Measured on the dev machine (8 logical CPUs, onnxruntime 1.32 CPU provider, 1280×886 photo, 6 faces batched):
SCRFD-10GF 640² ≈ 90 ms/frame · ArcFace R50 ≈ 85 ms/face · AdaFace IR-101 ≈ 80 ms/face.
So one frame with 3 faces and both recognizers ≈ 0.6 s on CPU. For faster live view use a CUDA GPU
(`onnxruntime-gpu`), a smaller `detector.input_size`, or a single recognizer.
Laptop CPU (i5-1145G7, 4C/8T, model-only timings, median of 20): SCRFD-10GF 640² ≈ 154 ms, 320² ≈ 43 ms;
ArcFace R50 ≈ 109 ms/face. The shipped config uses 320² (and `auth.detect_size` 320²): ~1.75× faster per frame with
one face, at the cost of missing small/distant faces — raise it back to 640² for wide or far cameras.
