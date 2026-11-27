"""`facegate benchmark`: compare every model on disk by speed, memory and accuracy — the data behind Model insights.

Why a separate tool (not live metrics): live numbers only cover the models that are *loaded*, on whatever traffic
happened. Choosing a model needs the same measurements for every candidate, under the same conditions:

* **Speed + memory, one model per child process.** Each detector/recognizer file found in ``models/`` is loaded alone
  in a fresh process (``multiprocessing`` spawn), so its resident-memory growth and latency are not polluted by the
  others. Inference still goes through ``FacePipeline`` (it is the only owner of ONNX sessions).
* **Accuracy (optional, needs a labelled folder ``root/<person>/<image>``).** Every recognizer on disk embeds the same
  faces (configured detector): ROC AUC, EER, TAR@FAR (``evaluation.roc_metrics``) per model and for the fusion of the
  enabled ones.
* **Sign-in simulation.** People with more than ``enroll_per_person`` photos are enrolled with that many and sign in
  with the rest; everyone else tries to sign in as a stranger. For each threshold on ``threshold_grid`` it reports
  the share of genuine attempts accepted as the right person, accepted as the wrong person, and of strangers accepted
  — the 1:N numbers that set ``auth.face_threshold``. Decisions use the matcher's rules (max over templates, margin).

Only aggregate numbers are written; no images, names or embeddings. The dataset is identified by its folder name.
"""

from __future__ import annotations

import multiprocessing as mp
import platform
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import onnxruntime as ort
import psutil

from facegate.config import Settings
from facegate.evaluation import IMAGE_EXT, pair_scores, roc_metrics
from facegate.vision.align import ARCFACE_TEMPLATE
from facegate.vision.catalog import MODEL_INFO, info
from facegate.vision.types import Face

MISSING_FILE = "__benchmark_skip__.onnx"  # makes FacePipeline skip a model gracefully


# ---------------------------------------------------------------------- speed (child process)
def _isolated(settings_dump: dict[str, Any], role: str, name: str, file: str, runs: int, sample: str | None) -> dict:
    """Load exactly one model in this (child) process; return load time, memory growth and latency."""
    from facegate.vision.pipeline import FacePipeline

    s = Settings.model_validate(settings_dump)
    s.auth.liveness.mode = "off"
    for cfg in s.recognizers.values():
        cfg.enabled = False
    if role == "detector":
        s.detector.name, s.detector.file = name, file  # type: ignore[assignment]
    else:
        s.detector.file = MISSING_FILE
        s.recognizers[name].enabled, s.recognizers[name].file = True, file
    proc = psutil.Process()
    rss0 = proc.memory_info().rss
    t0 = time.perf_counter()
    pipe = FacePipeline.from_settings(s)  # includes one warm-up run per model
    load_ms = (time.perf_counter() - t0) * 1000
    rss = (proc.memory_info().rss - rss0) / 2**20
    st = next((m for m in pipe.status() if m.name == name), None)
    if st is None or not st.loaded:
        return {"error": st.error if st else "not loaded"}

    img = cv2.imread(sample) if sample else None
    if role == "detector":
        frame = img if img is not None else np.full((480, 640, 3), 127, np.uint8)
        fn = lambda: pipe.detect(frame)  # noqa: E731
    else:
        crop = np.random.default_rng(0).integers(0, 255, (112, 112, 3), dtype=np.uint8)
        face = Face(bbox=np.array([0, 0, 111, 111], np.float32), score=1.0, kps=ARCFACE_TEMPLATE.copy())
        fn = lambda: pipe.embed(crop, [face])  # noqa: E731  align + embed one face, as in sign-in
    for _ in range(2):
        fn()
    times = []
    for _ in range(runs):
        t = time.perf_counter()
        fn()
        times.append((time.perf_counter() - t) * 1000)
    a = np.array(times)
    return {
        "load_ms": round(load_ms),
        "rss_mb": round(rss, 1),
        "p50_ms": round(float(np.percentile(a, 50)), 1),
        "p95_ms": round(float(np.percentile(a, 95)), 1),
        "runs": runs,
        "provider": (st.providers or ["?"])[0].replace("ExecutionProvider", ""),
    }


def _candidates(settings: Settings) -> list[tuple[str, str, str]]:
    """(role, name, file) for every known model whose file exists — configured or not."""
    out = []
    det_files = {n: i["default_file"] for n, i in MODEL_INFO.items() if i["role"] == "detector"}
    det_files[settings.detector.name] = settings.detector.file
    for name, file in det_files.items():
        if (settings.models_dir / file).exists():
            out.append(("detector", name, file))
    for name, cfg in settings.recognizers.items():
        if (settings.models_dir / cfg.file).exists():
            out.append(("recognizer", name, cfg.file))
    return out


def speed(settings: Settings, sample: Path | None = None, log=print) -> list[dict[str, Any]]:
    ctx = mp.get_context("spawn")
    dump = settings.model_dump()
    rows = []
    enabled = {n for n, c in settings.recognizers.items() if c.enabled}
    for role, name, file in _candidates(settings):
        log(f"  speed: {name} ({file}) …")
        with ctx.Pool(1) as pool:
            res = pool.apply(
                _isolated, (dump, role, name, file, settings.benchmark.runs, str(sample) if sample else None)
            )
        in_use = name == settings.detector.name if role == "detector" else name in enabled
        meta = {k: v for k, v in info(name).items() if k != "default_file"}
        size = (settings.models_dir / file).stat().st_size / 2**20
        rows.append({"name": name, "file": file, "file_mb": round(size, 1), "in_use": in_use} | meta | res)
    return rows


# ---------------------------------------------------------------------- accuracy
def _collect(settings: Settings, root: Path, log=print) -> tuple[dict[str, np.ndarray], np.ndarray, int, int]:
    """Embed up to max_people × max_images_per_person faces with every recognizer on disk (configured detector)."""
    from facegate.vision.pipeline import FacePipeline

    s = settings.model_copy(deep=True)
    s.auth.liveness.mode = "off"
    for cfg in s.recognizers.values():
        cfg.enabled = (s.models_dir / cfg.file).exists()
    pipe = FacePipeline.from_settings(s)
    b = s.benchmark
    people = sorted(p for p in root.iterdir() if p.is_dir())
    if len(people) > b.max_people:
        pick = np.random.default_rng(b.seed).choice(len(people), b.max_people, replace=False)
        people = [people[i] for i in sorted(pick)]
    per: dict[str, list[np.ndarray]] = {m: [] for m in pipe.model_names}
    labels, skipped = [], 0
    for k, person in enumerate(people):
        imgs = sorted(f for f in person.iterdir() if f.suffix.lower() in IMAGE_EXT)[: b.max_images_per_person]
        for f in imgs:
            img = cv2.imread(str(f))
            faces = pipe.analyze(img, max_faces=1) if img is not None else []
            if not faces:
                skipped += 1
                continue
            for m in per:
                per[m].append(faces[0].embeddings[m])
            labels.append(k)
        if k % 50 == 0:
            log(f"  accuracy: {k}/{len(people)} people")
    return {m: np.stack(v) for m, v in per.items() if v}, np.array(labels), len(people), skipped


def _person_scores(mat: np.ndarray, rows: np.ndarray, enroll: np.ndarray, owner: np.ndarray, n: int) -> np.ndarray:
    sims = mat[rows] @ mat[enroll].T
    out = np.full((rows.size, n), -1.0)
    for j in range(n):
        out[:, j] = sims[:, owner == j].max(1)
    return out


def sign_in_curves(
    mats: dict[str, np.ndarray], labels: np.ndarray, fused_models: list[str], k: int, margin: float, grid: np.ndarray
) -> dict[str, Any]:
    """1:N sign-in simulation (see module docstring). Returns rates per threshold for each model and fusion."""
    ids, counts = np.unique(labels, return_counts=True)
    gallery = ids[counts > k]
    strangers = ids[counts <= k]
    if strangers.size == 0:  # everyone has many photos: every other gallery person becomes a stranger
        gallery, strangers = gallery[::2], gallery[1::2]
    idx = np.arange(labels.size)
    enroll = np.concatenate([idx[labels == g][:k] for g in gallery]) if gallery.size else np.array([], int)
    probes = np.concatenate([idx[labels == g][k:] for g in gallery]) if gallery.size else np.array([], int)
    stran = idx[np.isin(labels, strangers)]
    if enroll.size == 0 or probes.size == 0 or stran.size == 0:
        return {"error": f"Need people with more than {k} photos and others to act as strangers"}
    pos = {g: i for i, g in enumerate(gallery)}
    owner = np.array([pos[labels[e]] for e in enroll])
    truth = np.array([pos[labels[p]] for p in probes])

    scores = {
        m: (
            _person_scores(mats[m], probes, enroll, owner, gallery.size),
            _person_scores(mats[m], stran, enroll, owner, gallery.size),
        )
        for m in mats
    }
    if len(fused_models) > 1:
        scores["fusion"] = tuple(np.mean([scores[m][i] for m in fused_models], 0) for i in (0, 1))  # type: ignore

    def rates(ps: np.ndarray, truth_or_none: np.ndarray | None) -> tuple[np.ndarray, np.ndarray]:
        order = np.argsort(-ps, 1)
        best = ps[np.arange(len(ps)), order[:, 0]]
        runner = ps[np.arange(len(ps)), order[:, 1]] if ps.shape[1] > 1 else np.full(len(ps), -1.0)
        t = grid[:, None]
        accepted = (best >= t) & ~((runner >= t) & (best - runner < margin))  # (thresholds, attempts)
        if truth_or_none is None:
            return accepted.mean(1), accepted.mean(1)
        right = order[:, 0] == truth_or_none
        return (accepted & right).mean(1), (accepted & ~right).mean(1)

    curves = {}
    for m, (ps, ss) in scores.items():
        genuine, wrong = rates(ps, truth)
        stranger, _ = rates(ss, None)
        curves[m] = {
            "genuine": np.round(genuine, 4).tolist(),
            "wrong_person": np.round(wrong, 4).tolist(),
            "stranger": np.round(stranger, 4).tolist(),
        }
    return {
        "gallery_people": int(gallery.size),
        "enrolled_photos_per_person": k,
        "genuine_attempts": int(probes.size),
        "stranger_attempts": int(stran.size),
        "thresholds": np.round(grid, 3).tolist(),
        "curves": curves,
    }


def accuracy(settings: Settings, root: Path, log=print) -> dict[str, Any]:
    mats, labels, n_people, skipped = _collect(settings, root, log)
    enabled = [m for m, c in settings.recognizers.items() if c.enabled and m in mats]
    report: dict[str, Any] = {
        "dataset": root.name,
        "people": n_people,
        "images": int(labels.size),
        "skipped_no_face": skipped,
        "detector": settings.detector.name,
        "fused_models": enabled,
        "models": {},
    }
    all_scores = {}
    for m, mat in mats.items():
        log(f"  accuracy: ROC for {m}")
        s, same = pair_scores(mat, labels)
        all_scores[m] = s
        report["models"][m] = roc_metrics(s, same)
    if len(enabled) > 1:
        report["models"]["fusion"] = roc_metrics(np.mean([all_scores[m] for m in enabled], 0), same)
    b = settings.benchmark
    start, stop, step = b.threshold_grid
    grid = np.arange(start, stop + step / 2, step)
    log("  sign-in simulation …")
    report["sign_in"] = sign_in_curves(mats, labels, enabled, b.enroll_per_person, settings.matching.margin, grid)
    return report


# ---------------------------------------------------------------------- report
def run(settings: Settings, root: Path | None = None, log=print) -> dict[str, Any]:
    sample = None
    if root is not None:
        sample = next(
            (
                f
                for p in sorted(root.iterdir())
                if p.is_dir()
                for f in sorted(p.iterdir())
                if f.suffix.lower() in IMAGE_EXT
            ),
            None,
        )
    vm = psutil.virtual_memory()
    busy = psutil.cpu_percent(interval=1.0)  # other load on the machine just before timing (inflates latency)
    report = {
        "created": datetime.now(UTC).isoformat(timespec="seconds"),
        "machine": {
            "cpu": platform.processor() or platform.machine(),
            "logical_cpus": psutil.cpu_count(),
            "memory_gb": round(vm.total / 2**30, 1),
            "os": f"{platform.system()} {platform.release()}",
            "onnxruntime": ort.__version__,
            "providers": settings.runtime.providers,
            "cpu_busy_before_percent": busy,
        },
        "settings": {
            "detector": settings.detector.name,
            "detector_input": list(settings.detector.input_size),
            "recognizers": [m for m, c in settings.recognizers.items() if c.enabled],
            "mode": settings.matching.mode,
            "thresholds": {m: c.threshold for m, c in settings.recognizers.items()},
            "fusion_threshold": settings.matching.fusion_threshold,
            "margin": settings.matching.margin,
            "face_mode": settings.auth.face_mode,
            "face_threshold": settings.auth.face_threshold,
            "learn_min_score": settings.auth.adaptive.min_score,
        },
        "speed": speed(settings, sample, log),
        "accuracy": accuracy(settings, root, log) if root is not None else None,
    }
    return report
