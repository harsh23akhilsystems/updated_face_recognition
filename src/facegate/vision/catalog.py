"""What each supported model *is*: role, architecture, source and licence — facts the Model insights page shows
next to the measurements, so "why this model" includes "may we ship it" (see SECURITY.md → Model licences).

``default_file`` is the file name FaceGate's download/export scripts produce; the benchmark uses it to find models
that are on disk but not configured (e.g. the detector that is not selected).
"""

from __future__ import annotations

from typing import Any

MODEL_INFO: dict[str, dict[str, Any]] = {
    "yunet": {
        "role": "detector",
        "label": "YuNet",
        "architecture": "YuNet, 5 landmarks",
        "source": "OpenCV Zoo",
        "licence": "MIT",
        "commercial": True,
        "default_file": "face_detection_yunet_2026may.onnx",
    },
    "scrfd": {
        "role": "detector",
        "label": "SCRFD-10GF",
        "architecture": "SCRFD-10GF, 5 landmarks",
        "source": "InsightFace buffalo_l",
        "licence": "Non-commercial research only",
        "commercial": False,
        "default_file": "det_10g.onnx",
    },
    "sface": {
        "role": "recognizer",
        "label": "SFace",
        "architecture": "MobileFaceNet, 128-d",
        "source": "OpenCV Zoo",
        "licence": "Apache-2.0",
        "commercial": True,
        "default_file": "face_recognition_sface_2021dec.onnx",
    },
    "auraface": {
        "role": "recognizer",
        "label": "AuraFace v1",
        "architecture": "ResNet-100, 512-d",
        "source": "fal.ai",
        "licence": "Apache-2.0",
        "commercial": True,
        "default_file": "auraface_v1_r100.onnx",
    },
    "arcface": {
        "role": "recognizer",
        "label": "ArcFace R50",
        "architecture": "ResNet-50, 512-d",
        "source": "InsightFace buffalo_l",
        "licence": "Non-commercial research only",
        "commercial": False,
        "default_file": "w600k_r50.onnx",
    },
    "adaface": {
        "role": "recognizer",
        "label": "AdaFace IR-101",
        "architecture": "IR-101, 512-d",
        "source": "mk-minchul/AdaFace",
        "licence": "Research-only training data",
        "commercial": False,
        "default_file": "adaface_ir101_webface12m.onnx",
    },
}


def info(name: str) -> dict[str, Any]:
    return MODEL_INFO.get(name, {"role": "unknown", "label": name, "licence": "unknown", "commercial": False})
