# models/

ONNX weights live here and are git-ignored. Expected files (names configurable in `configs/config.yaml`):

| File | Model | How to get it |
|---|---|---|
| `det_10g.onnx` | SCRFD-10GF detector + 5 landmarks | `make models` |
| `w600k_r50.onnx` | ArcFace ResNet-50 (WebFace600K) | `make models` |
| `adaface_ir101_webface12m.onnx` | AdaFace IR-101 (WebFace12M) | download the `.ckpt`, then `make install-export adaface ADAFACE_CKPT=…` |
| `face_detection_yunet_2026may.onnx` | YuNet detector + 5 landmarks (MIT) | `make models-commercial` |
| `face_recognition_sface_2021dec.onnx` | SFace MobileFaceNet, 128-d (Apache-2.0) | `make models-commercial` |
| `auraface_v1_r100.onnx` | AuraFace v1 ResNet-100, 512-d (Apache-2.0) | `make models-commercial` |

The first three are research-only; the last three are the commercially usable set.

See `src/facegate/vision/SPEC.md` for preprocessing details and `SECURITY.md` for licences.
