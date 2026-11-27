"""YuNet face detector (ONNX), decoded without OpenCV's ``FaceDetectorYN`` wrapper.

Why YuNet: it is MIT-licensed (OpenCV Zoo, Shiqi Yu), unlike InsightFace's SCRFD packs which are research-only, so a
product can ship it. It is also tiny (~230 KB) and fast on CPU. Like SCRFD it predicts 5 landmarks, which the
ArcFace-template alignment in ``align.py`` needs.

Why decode it ourselves instead of ``cv2.FaceDetectorYN``: every model runs through ONNX Runtime (one provider choice,
one place that owns sessions — see ``onnx_utils.py``). The decode below mirrors OpenCV's ``face_detect.cpp`` and is
checked against ``cv2.FaceDetectorYN`` by ``tests/test_vision.py`` when the model file is present.

Model contract (``face_detection_yunet_2026may.onnx``, dynamic H/W):
* input ``(1, 3, H, W)`` float32, **BGR**, raw 0..255 (no mean/std), H and W multiples of 32;
* per stride 8/16/32 and per grid cell (row-major): ``cls``, ``obj`` (1 each), ``bbox`` (cx, cy offsets in cells,
  log w, log h), ``kps`` (5 × (x, y) offsets in cells);
* score = sqrt(clip(cls) · clip(obj)); landmarks come in image-left-first order (right eye of the person first),
  the same order as SCRFD and the ArcFace template.
"""

from __future__ import annotations

import cv2
import numpy as np

from facegate.vision.detector import LetterboxDetector
from facegate.vision.onnx_utils import create_session
from facegate.vision.types import Face


class YuNetDetector(LetterboxDetector):
    """Letterbox → YuNet → grid decode → NMS → rescale to the original image."""

    strides = [8, 16, 32]

    def __init__(
        self,
        model_path,
        providers: list[str],
        input_size: tuple[int, int] = (640, 640),
        score_threshold: float = 0.6,
        nms_threshold: float = 0.3,
        max_faces: int = 20,
        intra_op_threads: int = 0,
    ) -> None:
        self.session = create_session(model_path, providers, intra_op_threads)
        inp = self.session.get_inputs()[0]
        self.input_name = inp.name
        names = {o.name for o in self.session.get_outputs()}
        missing = [f"{k}_{s}" for k in ("cls", "obj", "bbox", "kps") for s in self.strides if f"{k}_{s}" not in names]
        if missing:
            raise ValueError(f"Not a YuNet export (missing outputs {missing})")
        if isinstance(inp.shape[2], int):
            raise ValueError(
                "This YuNet export has a fixed input size; use face_detection_yunet_2026may.onnx (dynamic H/W)"
            )
        self.output_names = [f"{k}_{s}" for k in ("cls", "obj", "bbox", "kps") for s in self.strides]
        self.input_size = tuple(input_size)
        self.score_threshold = score_threshold
        self.nms_threshold = nms_threshold
        self.max_faces = max_faces
        self._grid_cache: dict[tuple[int, int], np.ndarray] = {}

    def _grid(self, rows: int, cols: int) -> np.ndarray:
        """(rows*cols, 2) cell coordinates as (col, row), row-major like the model's anchor order."""
        key = (rows, cols)
        if key not in self._grid_cache:
            r, c = np.mgrid[:rows, :cols]
            self._grid_cache[key] = np.stack([c.ravel(), r.ravel()], axis=-1).astype(np.float32)
        return self._grid_cache[key]

    def detect(
        self, img_bgr: np.ndarray, input_size: tuple[int, int] | None = None, max_side: int | None = None
    ) -> list[Face]:
        canvas, scale = self._letterbox(img_bgr, tuple(input_size) if input_size else None, max_side)
        blob = cv2.dnn.blobFromImage(canvas)  # BGR, raw 0..255, NCHW float32
        outs = dict(zip(self.output_names, self.session.run(self.output_names, {self.input_name: blob}), strict=True))
        in_h, in_w = blob.shape[2:]

        scores_l, boxes_l, kps_l = [], [], []
        for s in self.strides:
            cls = np.clip(outs[f"cls_{s}"].reshape(-1), 0.0, 1.0)
            obj = np.clip(outs[f"obj_{s}"].reshape(-1), 0.0, 1.0)
            score = np.sqrt(cls * obj)
            pos = np.where(score >= self.score_threshold)[0]
            if pos.size == 0:
                continue
            grid = self._grid(in_h // s, in_w // s)[pos]
            bbox = outs[f"bbox_{s}"].reshape(-1, 4)[pos]
            kps = outs[f"kps_{s}"].reshape(-1, 10)[pos].reshape(-1, 5, 2)
            centre = (grid + bbox[:, :2]) * s
            wh = np.exp(bbox[:, 2:]) * s
            boxes_l.append(np.hstack([centre - wh / 2, centre + wh / 2]))
            kps_l.append((kps + grid[:, None, :]) * s)
            scores_l.append(score[pos])

        if not scores_l:
            return []
        scores = np.concatenate(scores_l)
        return self._finish(img_bgr, np.concatenate(boxes_l) / scale, scores, np.concatenate(kps_l) / scale)
