"""Model insights: live metrics, decision explanations, the /insights endpoint and the benchmark's sign-in maths."""

from __future__ import annotations

import json

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from facegate.api.main import create_app
from facegate.benchmark import sign_in_curves
from facegate.gallery.matcher import MatchResult, explain
from facegate.metrics import Metrics
from tests.conftest import face_image, signed_in_client


def test_metrics_latency_window_and_merged_decisions():
    m = Metrics(window=3)
    for v in (10, 20, 30, 40):
        m.record("embed:x", v)
    lat = m.latency()["embed:x"]
    assert lat["window"] == 3 and lat["count"] == 4 and lat["p50"] == 30 and lat["last"] == 40
    with m.timer("match") as t:
        pass
    assert t["ms"] >= 0 and m.latency()["match"]["count"] == 1
    for _ in range(3):
        m.add_decision("sign_in", {"outcome": "framing", "explanation": "closer"}, merge_key=("framing", "closer"))
    m.add_decision("sign_in", {"outcome": "signed_in", "explanation": "ok"})
    d = m.decisions()["sign_in"]
    assert [x["outcome"] for x in d] == ["signed_in", "framing"] and d[1]["repeats"] == 3
    assert "_key" not in d[0]
    r = m.resources()
    assert r["process_rss_mb"] > 0 and r["logical_cpus"] >= 1


def test_explain_says_why():
    thr = {"a": 0.4, "b": 0.3}
    ok = MatchResult("match", "p1", 0.62, 0.5, {"a": 0.7, "b": 0.54}, 0.2)
    assert explain(ok, "fusion", thr, 0.05, "Ann").startswith("Accepted as Ann: fusion score 0.62 ≥ threshold 0.50")
    low = MatchResult("unknown", None, 0.31, 0.5, {"a": 0.3, "b": 0.32}, None)
    assert "below the threshold 0.50" in explain(low, "fusion", thr, 0.05, None)
    close = MatchResult("uncertain", "p1", 0.6, 0.5, {}, 0.58)
    assert "Too close to call" in explain(close, "fusion", thr, 0.05, "Ann")
    strict = MatchResult("unknown", None, 0.5, 0.3, {"a": 0.35, "b": 0.6}, None)
    assert "a 0.35 < 0.40" in explain(strict, "strict", thr, 0.05, None)


def test_insights_endpoint_reports_live_decisions_and_benchmark(service, settings):
    report = {"created": "2026-01-01T00:00:00+00:00", "machine": {}, "speed": [], "accuracy": None}
    settings.benchmark_report_path.parent.mkdir(parents=True, exist_ok=True)
    settings.benchmark_report_path.write_text(json.dumps(report))
    with signed_in_client(service) as c:
        pid = c.app.state.service.store.create_person("Ann")["id"]
        c.app.state.service.enroll(pid, [(f"{i}.png", face_image(1, i + 1)) for i in range(2)])
        png = cv2.imencode(".png", face_image(1, 9))[1].tobytes()
        assert c.post("/api/v1/recognize", files={"image": ("q.png", png, "image/png")}).status_code == 200
        j = c.get("/api/v1/insights").json()
    assert j["benchmark"]["created"] == report["created"]
    assert "request:recognize" in j["latency"] and "match" in j["latency"]
    rec = j["decisions"]["recognize"][0]
    assert rec["outcome"] == "match" and rec["person"] == "Ann" and rec["explanation"].startswith("Accepted as Ann")
    assert set(rec["per_model"]) == {"arcface", "adaface"}
    assert j["setup"]["recognizers"] == ["arcface", "adaface"] and j["resources"]["process_rss_mb"] > 0
    assert {m["name"] for m in j["models"]} >= {"arcface", "adaface"}


def test_sign_in_attempts_are_explained(service):
    with TestClient(create_app(service), follow_redirects=False) as c:
        auth = c.app.state.auth
        pid = c.app.state.service.store.create_person("Bo")["id"]
        c.app.state.service.enroll(pid, [(f"{i}.png", face_image(2, i + 1)) for i in range(3)])
        auth.create_user("bo", "pw-bo-123", person_id=pid)
        png = lambda img: {"image": ("f.png", cv2.imencode(".png", img)[1].tobytes(), "image/png")}  # noqa: E731
        assert c.post("/auth/face", files=png(face_image(2, 7))).status_code == 200
        assert c.post("/auth/face", files=png(face_image(3, 1))).status_code == 401
        d = c.app.state.service.pipeline.metrics.decisions()["sign_in"]
    assert d[0]["outcome"] in ("refused", "unknown") and d[0]["explanation"].startswith(("Not recognised", "Refused"))
    assert d[1]["outcome"] == "signed_in" and d[1]["explanation"].startswith("Signed in as bo.")


def test_sign_in_curves_count_genuine_wrong_and_strangers():
    rng = np.random.default_rng(0)
    proto = rng.normal(size=(6, 16))
    labels, vecs = [], []
    for pid in range(6):  # people 0-3 have 5 photos (gallery), 4-5 have 1 (strangers)
        for _ in range(5 if pid < 4 else 1):
            v = proto[pid] + rng.normal(scale=0.05, size=16)
            vecs.append(v / np.linalg.norm(v))
            labels.append(pid)
    mats = {"m": np.array(vecs, np.float32)}
    grid = np.array([0.0, 0.5, 1.01])
    out = sign_in_curves(mats, np.array(labels), ["m"], k=3, margin=0.05, grid=grid)
    c = out["curves"]["m"]
    assert out["gallery_people"] == 4 and out["genuine_attempts"] == 8 and out["stranger_attempts"] == 2
    assert c["genuine"][1] == 1.0 and c["wrong_person"][1] == 0.0  # clean clusters: all right at 0.5
    assert c["genuine"][2] == 0.0 and c["stranger"][2] == 0.0  # nothing clears 1.01
    assert c["stranger"][0] == pytest.approx(1.0)  # at 0.0 every stranger matches someone
