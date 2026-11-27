"""Copy a FaceGate SQLite gallery (``data/facegate.db``) into MongoDB.

Usage: ``make migrate-mongo`` or ``python scripts/migrate_sqlite_to_mongo.py [--sqlite PATH] [--replace]``.
MongoDB URI and database name come from ``configs/config.yaml`` (``database:``) or ``FG_MONGO_URI``.

Everything is copied with its original ids, so links between people, photos, events and logins stay intact,
existing browser sessions keep working, and passwords are unchanged (only their hashes are stored).
The SQLite file is opened read-only and left untouched as a backup.

Without ``--replace`` the script refuses to write into a database that already holds people, photos or more
than the single ``admin`` account a fresh server creates on first start.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

from facegate.auth import ensure_indexes
from facegate.config import get_settings
from facegate.gallery.store import GalleryStore

COLLECTIONS = ("people", "samples", "events", "users", "sessions", "login_events", "counters")


def _rows(conn: sqlite3.Connection, table: str) -> list[dict]:
    exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone()
    return [dict(r) for r in conn.execute(f"SELECT * FROM {table}")] if exists else []


def migrate(sqlite_path: Path, store: GalleryStore) -> dict[str, int]:
    conn = sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    db = store.db

    embeddings: dict[str, dict] = {}
    for e in _rows(conn, "embeddings"):
        embeddings.setdefault(e["sample_id"], {})[e["model"]] = {"dim": e["dim"], "vector": bytes(e["vector"])}

    people = [
        {
            "_id": p["id"],
            "name": p["name"],
            "employee_id": p["employee_id"] or None,
            "department": p["department"],
            "notes": p["notes"],
            "active": bool(p["active"]),
            "profile_sample_id": p.get("profile_sample_id"),
            "created_at": p["created_at"],
            "updated_at": p["updated_at"],
        }
        for p in _rows(conn, "people")
    ]
    samples = [
        {
            "_id": s["id"],
            "person_id": s["person_id"],
            "det_score": s["det_score"],
            "sharpness": s["sharpness"],
            "face_px": s["face_px"],
            "thumb": None if s["thumb"] is None else bytes(s["thumb"]),
            "has_thumb": s["thumb"] is not None,
            "created_at": s["created_at"],
            "yaw": s.get("yaw"),
            "pitch": s.get("pitch"),
            "source": s.get("source") or "enroll",
            "embeddings": embeddings.get(s["id"], {}),
        }
        for s in _rows(conn, "samples")
    ]
    events = [
        {k: e[k] for k in ("ts", "person_id", "name", "status", "score", "mode", "source")}
        | {
            "_id": e["id"],
            "thumb": None if e["thumb"] is None else bytes(e["thumb"]),
            "has_thumb": e["thumb"] is not None,
        }
        for e in _rows(conn, "events")
    ]
    users = [
        {
            "_id": u["id"],
            "username": u["username"],
            "username_key": u["username"].strip().lower(),
            "display_name": u["display_name"],
            "password_hash": u["password_hash"],
            "role": u["role"],
            "person_id": u["person_id"],
            "active": bool(u["active"]),
            "created_at": u["created_at"],
        }
        for u in _rows(conn, "users")
    ]
    sessions = [
        {k: s[k] for k in ("user_id", "method", "created_at", "expires_at")} | {"_id": s["token_hash"]}
        for s in _rows(conn, "sessions")
    ]
    login_events = [{k: v for k, v in e.items() if k != "id"} | {"_id": e["id"]} for e in _rows(conn, "login_events")]
    conn.close()

    for name, docs in (
        ("people", people),
        ("samples", samples),
        ("events", events),
        ("users", users),
        ("sessions", sessions),
        ("login_events", login_events),
    ):
        if docs:
            db[name].insert_many(docs, ordered=True)
    # Integer ids continue after the highest migrated one.
    for name, docs in (("events", events), ("users", users), ("login_events", login_events)):
        db.counters.update_one({"_id": name}, {"$set": {"seq": max((d["_id"] for d in docs), default=0)}}, upsert=True)
    return {
        "people": len(people),
        "samples": len(samples),
        "embeddings": sum(len(s["embeddings"]) for s in samples),
        "events": len(events),
        "users": len(users),
        "sessions": len(sessions),
        "login_events": len(login_events),
    }


def main() -> None:
    settings = get_settings()
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sqlite", type=Path, default=settings.database_path, help="default: paths.database")
    ap.add_argument("--replace", action="store_true", help="wipe FaceGate's collections in MongoDB first")
    args = ap.parse_args()
    if not args.sqlite.is_file():
        raise SystemExit(f"No SQLite gallery at {args.sqlite}")

    store = GalleryStore.from_settings(settings)
    db = store.db
    fresh = (
        db.people.count_documents({}) == 0
        and db.samples.count_documents({}) == 0
        and db.users.count_documents({"username_key": {"$ne": "admin"}}) == 0
    )
    if not fresh and not args.replace:
        raise SystemExit(
            f"MongoDB database {settings.database.name!r} already has data. Re-run with --replace to overwrite it."
        )
    for name in COLLECTIONS:  # also clears the auto-created first-start admin
        db[name].drop()
    store.close()
    store = GalleryStore.from_settings(settings)  # recreate indexes on the empty collections
    ensure_indexes(store.db)
    counts = migrate(args.sqlite, store)
    store.close()
    print(f"Copied {args.sqlite} → MongoDB {settings.database.name!r}:", file=sys.stderr)
    for k, v in counts.items():
        print(f"  {k:<13} {v}", file=sys.stderr)


if __name__ == "__main__":
    main()
