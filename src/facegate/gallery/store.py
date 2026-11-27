"""MongoDB persistence for people, face samples (with their embeddings) and recognition events.

Document layout (one collection each):

* ``people``   — ``_id`` = hex id; ``employee_id`` is unique when set.
* ``samples``  — one face photo: quality, head pose, source, the 112x112 aligned ``thumb`` and **its embeddings**
  (``embeddings.<model> = {dim, vector}``). Keeping the vectors inside the sample makes adding a sample atomic
  without multi-document transactions (a standalone MongoDB has none), and deleting the sample deletes them too.
* ``events``   — recognition log; integer ``_id`` from ``counters`` because the API addresses events by number.

Embeddings are stored per *sample* and per *model*, so enabling a new recognizer later only requires re-embedding
stored thumbnails (``facegate reembed``), never re-photographing staff. Raw uploaded photos are never stored —
only the aligned crop (optional) and vectors.

MongoDB has no foreign keys, so the cascades SQLite used to do are explicit in ``delete_person``: the person's
samples go, and events and user accounts that pointed at the person keep their row with ``person_id = None``.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import numpy as np
from pymongo import ASCENDING, DESCENDING, MongoClient, ReturnDocument
from pymongo.errors import DuplicateKeyError, PyMongoError

if TYPE_CHECKING:
    from facegate.config import Settings

# Samples learned from confident face sign-ins (auth.adaptive) have source 'sign_in'; everything else was enrolled.
ENROLLED = {"source": {"$in": [None, "enroll"]}}
NO_THUMB = {"thumb": 0}  # projection: thumbnails are the heavy part of a sample/event


class DuplicateError(ValueError):
    """A unique field (employee ID, username, linked person) is already taken."""


class DatabaseUnavailable(RuntimeError):
    """MongoDB could not be reached at startup."""


def utcnow() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _like(text: str) -> dict[str, str]:
    """Case-insensitive substring match (what SQL ``LIKE '%text%'`` did)."""
    return {"$regex": re.escape(text), "$options": "i"}


def connect(uri: str, timeout_ms: int = 5000) -> MongoClient:
    if uri.startswith("mongomock://"):
        import mongomock  # test-only dependency

        return mongomock.MongoClient()
    return MongoClient(uri, serverSelectionTimeoutMS=timeout_ms, tz_aware=True)


class GalleryStore:
    def __init__(self, uri: str = "mongodb://localhost:27017", name: str = "facegate", timeout_ms: int = 5000) -> None:
        self.client = connect(uri, timeout_ms)
        self.db = self.client[name]
        try:
            self.client.admin.command("ping")
            self._indexes()
        except PyMongoError as exc:
            self.client.close()
            where = re.sub(r"//[^@/]*@", "//***@", uri)  # never print a password from the URI
            raise DatabaseUnavailable(
                f"Cannot reach MongoDB at {where} ({type(exc).__name__}). Start it with `make mongo` "
                "or set database.uri / FG_MONGO_URI."
            ) from exc
        self.people, self.samples, self.events = self.db.people, self.db.samples, self.db.events
        self.version = 0  # bumped on every gallery change so the matcher index knows to rebuild

    @classmethod
    def from_settings(cls, settings: Settings) -> GalleryStore:
        cfg = settings.database
        return cls(cfg.uri, cfg.name, cfg.timeout_ms)

    def _indexes(self) -> None:
        db = self.db
        db.people.create_index("employee_id", unique=True, partialFilterExpression={"employee_id": {"$type": "string"}})
        db.samples.create_index([("person_id", ASCENDING), ("created_at", ASCENDING)])
        db.events.create_index("ts")

    def close(self) -> None:
        self.client.close()

    def next_id(self, name: str) -> int:
        """Auto-increment integer id (events, users, login events) — what SQLite's AUTOINCREMENT gave."""
        doc = self.db.counters.find_one_and_update(
            {"_id": name}, {"$inc": {"seq": 1}}, upsert=True, return_document=ReturnDocument.AFTER
        )
        return int(doc["seq"])

    def _touch(self) -> None:
        self.version += 1

    # ------------------------------------------------------------------ people
    def create_person(
        self, name: str, employee_id: str | None = None, department: str | None = None, notes: str | None = None
    ) -> dict[str, Any]:
        pid, now = uuid.uuid4().hex, utcnow()
        doc = {
            "_id": pid,
            "name": name.strip(),
            "employee_id": employee_id or None,
            "department": department,
            "notes": notes,
            "active": True,
            "profile_sample_id": None,
            "created_at": now,
            "updated_at": now,
        }
        try:
            self.people.insert_one(doc)
        except DuplicateKeyError as exc:
            raise DuplicateError("employee_id") from exc
        self._touch()
        return self.get_person(pid)  # type: ignore[return-value]

    def update_person(self, pid: str, **fields: Any) -> dict[str, Any] | None:
        allowed = {"name", "employee_id", "department", "notes", "active", "profile_sample_id"}
        sets = {k: v for k, v in fields.items() if k in allowed}
        if sets:
            if "active" in sets:
                sets["active"] = bool(sets["active"])
            if "employee_id" in sets:
                sets["employee_id"] = sets["employee_id"] or None
            try:
                self.people.update_one({"_id": pid}, {"$set": sets | {"updated_at": utcnow()}})
            except DuplicateKeyError as exc:
                raise DuplicateError("employee_id") from exc
            self._touch()
        return self.get_person(pid)

    def delete_person(self, pid: str) -> bool:
        deleted = self.people.delete_one({"_id": pid}).deleted_count > 0
        if deleted:
            self.samples.delete_many({"person_id": pid})
            self.events.update_many({"person_id": pid}, {"$set": {"person_id": None}})
            self.db.users.update_many({"person_id": pid}, {"$set": {"person_id": None}})
        self._touch()
        return deleted

    def get_person(self, pid: str) -> dict[str, Any] | None:
        rows = self.list_people(person_id=pid)
        return rows[0] if rows else None

    def list_people(self, query: str | None = None, person_id: str | None = None) -> list[dict[str, Any]]:
        flt: dict[str, Any] = {}
        if person_id:
            flt["_id"] = person_id
        if query:
            flt["$or"] = [{"name": _like(query)}, {"employee_id": _like(query)}, {"department": _like(query)}]
        people = list(self.people.find(flt))
        by_person: dict[str, list[dict]] = {p["_id"]: [] for p in people}
        if by_person:
            proj = {"person_id": 1, "yaw": 1, "pitch": 1, "sharpness": 1, "det_score": 1}
            for s in self.samples.find({"person_id": {"$in": list(by_person)}} | ENROLLED, proj):
                by_person[s["person_id"]].append(s)
        out = []
        for p in sorted(people, key=lambda p: p["name"].lower()):
            enrolled = by_person[p["_id"]]
            out.append(
                _person(p) | {"sample_count": len(enrolled), "cover_sample_id": _cover(p, enrolled, self.samples)}
            )
        return out

    # ------------------------------------------------------------------ samples
    def add_sample(
        self,
        person_id: str,
        det_score: float,
        sharpness: float,
        face_px: float,
        embeddings: dict[str, np.ndarray],
        thumb: bytes | None,
        pose: tuple[float, float] | None = None,
        source: str = "enroll",
    ) -> str:
        sid = uuid.uuid4().hex
        yaw, pitch = pose if pose else (None, None)
        self.samples.insert_one(
            {
                "_id": sid,
                "person_id": person_id,
                "det_score": float(det_score),
                "sharpness": float(sharpness),
                "face_px": float(face_px),
                "thumb": thumb,
                "has_thumb": thumb is not None,
                "created_at": utcnow(),
                "yaw": None if yaw is None else float(yaw),
                "pitch": None if pitch is None else float(pitch),
                "source": source,
                "embeddings": {m: _vec(v) for m, v in embeddings.items()},
            }
        )
        self._touch()
        return sid

    def set_embedding(self, sample_id: str, model: str, vector: np.ndarray) -> None:
        self.samples.update_one({"_id": sample_id}, {"$set": {f"embeddings.{model}": _vec(vector)}})
        self._touch()

    def list_samples(self, person_id: str) -> list[dict[str, Any]]:
        rows = self.samples.find({"person_id": person_id}, NO_THUMB).sort([("created_at", ASCENDING), ("_id", 1)])
        return [
            {
                "id": s["_id"],
                "person_id": s["person_id"],
                "det_score": s["det_score"],
                "sharpness": s["sharpness"],
                "face_px": s["face_px"],
                "created_at": s["created_at"],
                "yaw": s.get("yaw"),
                "pitch": s.get("pitch"),
                "source": s.get("source") or "enroll",
                "has_thumb": bool(s.get("has_thumb")),
                "models": sorted(s.get("embeddings") or {}),
            }
            for s in rows
        ]

    def count_samples(self, person_id: str) -> int:
        """Operator-enrolled samples only — learned sign-in samples never use up the enrollment limit."""
        return self.samples.count_documents({"person_id": person_id} | ENROLLED)

    def prune_learned(self, person_id: str, keep: int, max_age_days: int) -> int:
        """Drop a person's learned sign-in samples older than ``max_age_days`` and all but the newest ``keep``."""
        cutoff = (datetime.now(UTC) - timedelta(days=max_age_days)).isoformat(timespec="seconds")
        learned = {"person_id": person_id, "source": "sign_in"}
        n = self.samples.delete_many(learned | {"created_at": {"$lt": cutoff}}).deleted_count
        extra = [s["_id"] for s in self.samples.find(learned, {"_id": 1}).sort("created_at", DESCENDING).skip(keep)]
        if extra:
            n += self.samples.delete_many({"_id": {"$in": extra}}).deleted_count
        if n:
            self._touch()
        return n

    def get_thumb(self, sample_id: str) -> bytes | None:
        doc = self.samples.find_one({"_id": sample_id}, {"thumb": 1})
        return doc.get("thumb") if doc else None

    def set_pose(self, sample_id: str, yaw: float, pitch: float) -> None:
        self.samples.update_one({"_id": sample_id}, {"$set": {"yaw": float(yaw), "pitch": float(pitch)}})

    def iter_unposed_thumbs(self) -> list[tuple[str, bytes]]:
        return [(s["_id"], s["thumb"]) for s in self.samples.find({"yaw": None, "has_thumb": True}, {"thumb": 1})]

    def iter_thumbs(self) -> Iterator[tuple[str, bytes]]:
        rows = list(self.samples.find({"has_thumb": True}, {"thumb": 1}))
        yield from ((s["_id"], s["thumb"]) for s in rows)

    def delete_sample(self, sample_id: str, person_id: str | None = None) -> bool:
        flt = {"_id": sample_id} | ({"person_id": person_id} if person_id else {})
        deleted = self.samples.delete_one(flt).deleted_count > 0
        self._touch()
        return deleted

    def load_embeddings(self, model: str, active_only: bool = True) -> tuple[np.ndarray, list[str]]:
        """Return ``(N, D)`` matrix and the person id of each row for one model."""
        people = {p["_id"] for p in self.people.find({"active": True} if active_only else {}, {"_id": 1})}
        key = f"embeddings.{model}"
        rows = [
            s
            for s in self.samples.find(
                {key: {"$exists": True}, "person_id": {"$in": list(people)}}, {key: 1, "person_id": 1}
            )
        ]
        if not rows:
            return np.zeros((0, 0), dtype=np.float32), []
        mat = np.stack(
            [
                np.frombuffer(s["embeddings"][model]["vector"], dtype=np.float32, count=s["embeddings"][model]["dim"])
                for s in rows
            ]
        )
        return mat, [s["person_id"] for s in rows]

    # ------------------------------------------------------------------ events
    def add_event(
        self,
        person_id: str | None,
        name: str | None,
        status: str,
        score: float | None,
        mode: str,
        source: str,
        thumb: bytes | None = None,
    ) -> int:
        eid = self.next_id("events")
        self.events.insert_one(
            {
                "_id": eid,
                "ts": utcnow(),
                "person_id": person_id,
                "name": name,
                "status": status,
                "score": None if score is None else float(score),
                "mode": mode,
                "source": source,
                "thumb": thumb,
                "has_thumb": thumb is not None,
            }
        )
        return eid

    def list_events(
        self, limit: int = 50, status: str | None = None, person_id: str | None = None, since: str | None = None
    ) -> list[dict[str, Any]]:
        flt: dict[str, Any] = {}
        if status:
            flt["status"] = status
        if person_id:
            flt["person_id"] = person_id
        if since:
            flt["ts"] = {"$gte": since}
        rows = self.events.find(flt, NO_THUMB).sort("_id", DESCENDING).limit(limit)
        return [
            {k: e.get(k) for k in ("ts", "person_id", "name", "status", "score", "mode", "source")}
            | {"id": e["_id"], "has_thumb": bool(e.get("has_thumb"))}
            for e in rows
        ]

    def get_event_thumb(self, event_id: int) -> bytes | None:
        doc = self.events.find_one({"_id": event_id}, {"thumb": 1})
        return doc.get("thumb") if doc else None

    def purge_events(self, older_than_days: int) -> int:
        cutoff = (datetime.now(UTC) - timedelta(days=older_than_days)).isoformat(timespec="seconds")
        return self.events.delete_many({"ts": {"$lt": cutoff}}).deleted_count

    # ------------------------------------------------------------------ stats
    def stats(self) -> dict[str, Any]:
        today = datetime.now(UTC).date().isoformat()
        people = self.people.count_documents({})
        with_samples = set(self.samples.distinct("person_id"))
        ids = [p["_id"] for p in self.people.find({}, {"_id": 1})]
        events_today: dict[str, int] = {}
        recognised: set[str] = set()
        hourly: dict[int, int] = {}
        for e in self.events.find({"ts": {"$gte": today}}, {"status": 1, "person_id": 1, "ts": 1}):
            events_today[e["status"]] = events_today.get(e["status"], 0) + 1
            if e["status"] == "match" and e.get("person_id"):
                recognised.add(e["person_id"])
            hour = int(e["ts"][11:13])
            hourly[hour] = hourly.get(hour, 0) + 1
        return {
            "people": people,
            "active_people": self.people.count_documents({"active": True}),
            "samples": self.samples.count_documents({}),
            "people_without_samples": sum(pid not in with_samples for pid in ids),
            "events_today": events_today,
            "recognised_today": len(recognised),
            "hourly_today": hourly,
        }


def _vec(v: np.ndarray) -> dict[str, Any]:
    return {"dim": int(v.shape[0]), "vector": v.astype(np.float32).tobytes()}


def _person(doc: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in doc.items() if k != "_id"}
    out["id"] = doc["_id"]
    out["active"] = bool(doc.get("active", True))
    for k in ("employee_id", "department", "notes", "profile_sample_id"):
        out.setdefault(k, None)
    return out


def _cover(person: dict[str, Any], enrolled: list[dict[str, Any]], samples: Any) -> str | None:
    """Profile photo: the operator's choice if it still exists, else the most frontal enrolled sample.

    Frontal = smallest |yaw| + |pitch| (a person's natural pitch offset is shared by all their photos, while
    chin-up/down shots differ by ≥ 0.07), then the best quality. Samples with unknown pose sort after posed ones.
    """
    chosen = person.get("profile_sample_id")
    if chosen and samples.count_documents({"_id": chosen, "person_id": person["_id"]}, limit=1):
        return chosen
    if not enrolled:
        return None

    def rank(s: dict[str, Any]) -> tuple:
        yaw, pitch = s.get("yaw"), s.get("pitch")
        return (yaw is None, abs(yaw or 0) + abs(pitch or 0), -(s["sharpness"] * s["det_score"]))

    return min(enrolled, key=rank)["_id"]
