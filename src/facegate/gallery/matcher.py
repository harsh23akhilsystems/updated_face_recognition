"""1:N identification and 1:1 verification over the enrolled gallery.

Decision logic (documented in ``gallery/SPEC.md``):

* Each person has several templates per model; a person's score is the ``max`` (or ``mean``)
  cosine over their templates.
* ``arcface`` / ``adaface`` / ``sface`` / ``auraface`` — use one model and its own threshold.
* ``fusion`` — average the two models' per-person scores, compare with ``fusion_threshold``.
  Averaging two partially independent models lowers variance, cutting false accepts.
* ``strict`` — both models must independently clear their thresholds *and* agree on the same
  person. Best for access control where a false accept costs more than a retry.
* Open-set safety: if the best person beats the runner-up by less than ``margin`` the result is
  ``uncertain`` rather than a guess.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field

import numpy as np

from facegate.config import COMBINED_MODES, MatchingCfg
from facegate.gallery.store import GalleryStore


@dataclass
class MatchResult:
    status: str  # match | unknown | uncertain
    person_id: str | None
    score: float  # decision score in the active mode
    threshold: float
    per_model: dict[str, float] = field(default_factory=dict)  # best person's score under each model
    runner_up_score: float | None = None


@dataclass
class _ModelIndex:
    matrix: np.ndarray  # (N, D)
    row_person: np.ndarray  # (N,) int index into people
    people: list[str]


class Matcher:
    def __init__(self, store: GalleryStore, model_thresholds: dict[str, float], cfg: MatchingCfg) -> None:
        self.store = store
        self.model_thresholds = dict(model_thresholds)
        self.cfg = cfg
        self._indexes: dict[str, _ModelIndex] = {}
        self._version = -1
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ index
    def _ensure_index(self, models: list[str]) -> None:
        with self._lock:
            if self._version == self.store.version and all(m in self._indexes for m in models):
                return
            self._indexes = {}
            for m in models:
                mat, owners = self.store.load_embeddings(m)
                people = sorted(set(owners))
                pos = {p: i for i, p in enumerate(people)}
                self._indexes[m] = _ModelIndex(mat, np.array([pos[o] for o in owners], dtype=np.int64), people)
            self._version = self.store.version

    def person_scores(self, model: str, query: np.ndarray) -> dict[str, float]:
        """Aggregate cosine similarity of ``query`` against every enrolled person for one model."""
        self._ensure_index([model])
        idx = self._indexes[model]
        if idx.matrix.size == 0:
            return {}
        sims = idx.matrix @ query.astype(np.float32)
        n = len(idx.people)
        if self.cfg.aggregate == "mean":
            sums = np.bincount(idx.row_person, weights=sims, minlength=n)
            counts = np.bincount(idx.row_person, minlength=n)
            agg = sums / np.maximum(counts, 1)
        else:
            agg = np.full(n, -1.0, dtype=np.float64)
            np.maximum.at(agg, idx.row_person, sims)
        return dict(zip(idx.people, agg.tolist(), strict=True))

    # ------------------------------------------------------------------ decisions
    def effective_mode(self, available: list[str], mode: str | None = None) -> str:
        """Fall back gracefully when the requested mode needs a model that is not loaded."""
        mode = mode or self.cfg.mode
        if mode in COMBINED_MODES and len(available) < 2:
            return available[0] if available else mode
        if mode not in COMBINED_MODES and mode not in available:
            return available[0] if available else mode
        return mode

    def identify(
        self, embeddings: dict[str, np.ndarray], mode: str | None = None, threshold: float | None = None
    ) -> MatchResult:
        """``threshold`` overrides the decision threshold of the mode (single model / fusion score; in ``strict``
        the fused score must also reach it). Sign-in uses this to be stricter than live recognition: 1:N against
        the whole gallery multiplies a 1:1 false-accept rate by the number of people enrolled."""
        available = [m for m in embeddings if m in self.model_thresholds]
        mode = self.effective_mode(available, mode)
        per_model = {m: self.person_scores(m, embeddings[m]) for m in available}

        if mode not in COMBINED_MODES:
            thr = self.model_thresholds[mode] if threshold is None else threshold
            return self._decide(per_model[mode], thr, per_model)

        people = set().union(*(s.keys() for s in per_model.values())) if per_model else set()
        fusion_thr = self.cfg.fusion_threshold if threshold is None else threshold
        if mode == "fusion":
            fused = {p: float(np.mean([per_model[m].get(p, -1.0) for m in available])) for p in people}
            return self._decide(fused, fusion_thr, per_model)

        # strict: each model must pick the same person above its own threshold.
        picks = {m: self._decide(per_model[m], self.model_thresholds[m], per_model) for m in available}
        ids = {r.person_id for r in picks.values()}
        fused = {p: float(np.mean([per_model[m].get(p, -1.0) for m in available])) for p in people}
        base = self._decide(fused, fusion_thr, per_model)
        fused_ok = threshold is None or base.status == "match"  # an explicit threshold also binds the fused score
        if all(r.status == "match" for r in picks.values()) and len(ids) == 1 and fused_ok:
            return MatchResult("match", ids.pop(), base.score, base.threshold, base.per_model, base.runner_up_score)
        status = "uncertain" if any(r.status == "match" for r in picks.values()) else "unknown"
        return MatchResult(
            status,
            base.person_id if status == "uncertain" else None,
            base.score,
            base.threshold,
            base.per_model,
            base.runner_up_score,
        )

    def _decide(
        self, scores: dict[str, float], threshold: float, per_model: dict[str, dict[str, float]]
    ) -> MatchResult:
        if not scores:
            return MatchResult("unknown", None, 0.0, threshold, {})
        ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
        best_id, best = ranked[0]
        runner = ranked[1][1] if len(ranked) > 1 else None
        best_per_model = {m: round(float(s.get(best_id, -1.0)), 4) for m, s in per_model.items()}
        if best < threshold:
            return MatchResult("unknown", None, best, threshold, best_per_model, runner)
        if runner is not None and runner >= threshold and best - runner < self.cfg.margin:
            return MatchResult("uncertain", best_id, best, threshold, best_per_model, runner)
        return MatchResult("match", best_id, best, threshold, best_per_model, runner)


def verify_scores(a: dict[str, np.ndarray], b: dict[str, np.ndarray]) -> dict[str, float]:
    """Cosine similarity per model between two faces (1:1)."""
    return {m: float(np.dot(a[m], b[m])) for m in a if m in b}


def explain(res: MatchResult, mode: str, model_thresholds: dict[str, float], margin: float, name: str | None) -> str:
    """One plain-language sentence saying *why* ``identify`` returned ``res`` (shown on the Model insights page)."""
    who = name or "the closest person"
    lead = None if res.runner_up_score is None else res.score - res.runner_up_score
    if mode == "strict":
        fails = [
            f"{m} {s:.2f} < {model_thresholds.get(m, 0):.2f}"
            for m, s in res.per_model.items()
            if s < model_thresholds.get(m, 0)
        ]
        if res.status == "match":
            return f"Accepted as {who}: every model agreed and each cleared its own threshold."
        if fails:
            return f"Refused: strict mode needs every model to agree, but {', '.join(fails)}."
    if res.status == "match":
        tail = f", {lead:.2f} ahead of the next person" if lead is not None else ""
        return f"Accepted as {who}: {mode} score {res.score:.2f} ≥ threshold {res.threshold:.2f}{tail}."
    if res.status == "uncertain":
        return (
            f"Too close to call: {who} scored {res.score:.2f} but the next person {res.runner_up_score:.2f} — "
            f"a lead of at least {margin:.2f} is required."
        )
    return f"Not recognised: the best {mode} score was {res.score:.2f}, below the threshold {res.threshold:.2f}."
