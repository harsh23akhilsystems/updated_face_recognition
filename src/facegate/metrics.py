"""Live performance metrics for the Model insights page: stage latency, resource use and recent decisions.

Why in memory only: these numbers answer "how is it running *right now*" and "why was that face accepted or
refused". They are operational telemetry, not records — nothing here is written to disk, the windows are small and
fixed, and a restart clears them. Decisions hold model scores, thresholds and a person's name (the same data the
Activity log already shows to signed-in operators), never images.

Stage keys used by the pipeline and services:
* ``detect:<detector>`` — one detector run on a frame;
* ``embed:<model>`` — one recognizer, **per face** (batch time ÷ faces);
* ``match`` — gallery search + decision;
* ``request:<kind>`` — a whole request server-side (``sign_in``, ``recognize``).
"""

from __future__ import annotations

import os
import threading
import time
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

import numpy as np
import psutil


class Metrics:
    def __init__(self, window: int = 300, decisions: int = 25) -> None:
        self._window = window
        self._samples: dict[str, deque[float]] = {}
        self._counts: dict[str, int] = {}
        self._decisions: dict[str, deque[dict[str, Any]]] = {}
        self._max_decisions = decisions
        self._lock = threading.Lock()
        self._proc = psutil.Process(os.getpid())
        self._proc.cpu_percent(None)  # prime: psutil reports CPU since the previous call
        self._started = time.time()

    # ------------------------------------------------------------------ latency
    def record(self, key: str, ms: float) -> None:
        with self._lock:
            self._samples.setdefault(key, deque(maxlen=self._window)).append(float(ms))
            self._counts[key] = self._counts.get(key, 0) + 1

    @contextmanager
    def timer(self, key: str) -> Iterator[dict[str, float]]:
        """``with metrics.timer("match") as t: ...`` records the block and leaves its ms in ``t["ms"]``."""
        out: dict[str, float] = {}
        t0 = time.perf_counter()
        try:
            yield out
        finally:
            out["ms"] = (time.perf_counter() - t0) * 1000
            self.record(key, out["ms"])

    def latency(self) -> dict[str, dict[str, float]]:
        """Per key over the recent window: median, 95th percentile, mean, last; ``count`` is since start."""
        with self._lock:
            snap = {k: (np.array(v), self._counts[k]) for k, v in self._samples.items() if v}
        return {
            k: {
                "p50": round(float(np.percentile(a, 50)), 1),
                "p95": round(float(np.percentile(a, 95)), 1),
                "mean": round(float(a.mean()), 1),
                "last": round(float(a[-1]), 1),
                "window": int(a.size),
                "count": n,
            }
            for k, (a, n) in sorted(snap.items())
        }

    # ------------------------------------------------------------------ decisions
    def add_decision(self, kind: str, decision: dict[str, Any], merge_key: tuple | None = None) -> None:
        """Newest first. With ``merge_key``, a decision equal to the newest one's key replaces it and bumps
        ``repeats`` — a live camera sends many near-identical frames and they must not flush the history."""
        entry = {"ts": datetime.now(UTC).isoformat(timespec="seconds"), "kind": kind, "repeats": 1} | decision
        with self._lock:
            q = self._decisions.setdefault(kind, deque(maxlen=self._max_decisions))
            if merge_key is not None and q and q[0].get("_key") == merge_key:
                entry["repeats"] = q[0]["repeats"] + 1
                q.popleft()
            entry["_key"] = merge_key
            q.appendleft(entry)

    def decisions(self) -> dict[str, list[dict[str, Any]]]:
        with self._lock:
            return {k: [{f: v for f, v in d.items() if f != "_key"} for d in q] for k, q in self._decisions.items()}

    # ------------------------------------------------------------------ resources
    def resources(self) -> dict[str, Any]:
        """This server process (CPU % since the previous call, 100 = one full core) and the machine."""
        with self._proc.oneshot():
            mem = self._proc.memory_info()
            cpu = self._proc.cpu_percent(None)
            threads = self._proc.num_threads()
        vm = psutil.virtual_memory()
        cores = psutil.cpu_count() or 1
        return {
            "process_cpu_percent": round(cpu, 1),
            "process_cpu_of_machine_percent": round(cpu / cores, 1),
            "process_rss_mb": round(mem.rss / 2**20, 1),
            "process_threads": threads,
            "machine_cpu_percent": round(psutil.cpu_percent(None), 1),
            "machine_memory_used_percent": round(vm.percent, 1),
            "machine_memory_total_mb": round(vm.total / 2**20),
            "logical_cpus": cores,
            "uptime_s": round(time.time() - self._started),
        }

    def reset(self) -> None:
        with self._lock:
            self._samples.clear()
            self._counts.clear()
            self._decisions.clear()
