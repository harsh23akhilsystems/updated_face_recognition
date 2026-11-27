"""Console sign-in: user accounts, server-side sessions, a login audit log, and face sign-in.

Ported from the Augastam face service and rebuilt on FaceGate's own models:

- **Passwords**: PBKDF2-SHA256 (stdlib) with a per-user salt; unknown usernames still pay the hashing cost so
  response time does not reveal which accounts exist.
- **Sessions**: random token in an HttpOnly cookie; only its SHA-256 is stored, so sessions can be revoked and a
  leaked database does not leak live tokens.
- **Face sign-in**: a user account is *linked* to a person in the FaceGate gallery (``users.person_id``). Signing
  in runs the normal pipeline + matcher (``auth.face_mode``, strict by default) and accepts only a ``match`` on a
  linked, active person. There is no second set of face templates — enrolling photos on the People page is
  what makes face sign-in work, and deleting the person removes it.
- **Lockout**: failures are counted from the audit log per username (password) and per client IP (face).

The collections (``users``, ``sessions``, ``login_events``) live in the gallery's MongoDB database. Users and
login events get integer ids from the store's ``counters`` (the API and cookies address users by number).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import re
import secrets
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
from pymongo import ASCENDING, DESCENDING
from pymongo.errors import DuplicateKeyError

from facegate import quality
from facegate.service import FaceService

log = logging.getLogger(__name__)

ROLES = ("admin", "staff")

# users:        {_id: int, username, username_key (lower-case, unique), display_name, password_hash,
#                role: admin|staff, person_id (gallery person for face sign-in; unique when set), active, created_at}
# sessions:     {_id: sha256(token), user_id, method: password|face, created_at, expires_at}
# login_events: {_id: int, ts, method: password|face|logout, username, user_id,
#                outcome: success|failed|rejected|locked, reason, score, client}


def ensure_indexes(db: Any) -> None:
    """Unique username (case-insensitive) and at most one active login per gallery person."""
    db.users.create_index("username_key", unique=True)
    db.users.create_index("person_id", unique=True, partialFilterExpression={"person_id": {"$type": "string"}})
    db.sessions.create_index("user_id")
    db.login_events.create_index([("method", ASCENDING), ("ts", ASCENDING)])


class AuthError(Exception):
    """A sign-in failure with the HTTP status and the message to show the user."""

    def __init__(self, status: int, message: str, quality: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.quality = quality  # framing feedback for the login camera on a 422


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(d: datetime) -> str:
    return d.isoformat(timespec="seconds")


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def hash_password(password: str, iterations: int) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    return f"pbkdf2_sha256${iterations}${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, it, salt, dk = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        calc = hashlib.pbkdf2_hmac("sha256", password.encode(), base64.b64decode(salt), int(it))
        return hmac.compare_digest(calc, base64.b64decode(dk))
    except (ValueError, TypeError):
        return False


@dataclass
class User:
    id: int
    username: str
    display_name: str
    role: str
    person_id: str | None
    created_at: str

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "username": self.username,
            "display_name": self.display_name,
            "role": self.role,
            "person_id": self.person_id,
            "face_login": self.person_id is not None,
            "created_at": self.created_at,
        }


def _user(row: Any) -> User | None:
    if row is None:
        return None
    return User(row["_id"], row["username"], row["display_name"], row["role"], row.get("person_id"), row["created_at"])


def _key(username: str) -> str:
    """Usernames are unique and matched case-insensitively (SQLite's COLLATE NOCASE)."""
    return username.strip().lower()


class AuthService:
    def __init__(self, face: FaceService) -> None:
        self.face = face
        self.cfg = face.settings.auth
        self.store = face.store
        self._dummy_hash = hash_password(secrets.token_hex(8), self.cfg.password_iterations)
        db = self.store.db
        self.users, self.sessions, self.login_events = db.users, db.sessions, db.login_events
        ensure_indexes(db)
        self.sessions.delete_many({"expires_at": {"$lte": _iso(_now())}})

    # ------------------------------------------------------------------ users
    def user_count(self) -> int:
        return self.users.count_documents({})

    def get_user(self, user_id: int) -> User | None:
        return _user(self.users.find_one({"_id": user_id, "active": True}))

    def get_by_username(self, username: str) -> User | None:
        return _user(self.users.find_one({"username_key": _key(username), "active": True}))

    def account_for_person(self, person_id: str, role: str = "staff") -> User:
        """Login linked to a gallery person: made on their first face sign-in, or by "Make admin" when adding them.

        The password is random and never shown, so the account is face-only until an admin sets a password.
        """
        person = self.face.store.get_person(person_id) or {}
        base = "".join(ch for ch in (person.get("name") or "person") if ch.isalnum() or ch in "._-") or "person"
        username, n = base, 2
        while self.users.count_documents({"username_key": _key(username)}, limit=1):
            username, n = f"{base}{n}", n + 1
        return self.create_user(username, secrets.token_urlsafe(24), person.get("name"), role, person_id)

    def default_admin(self) -> User | None:
        """The account every request acts as when ``auth.enabled`` is false."""
        return _user(next(iter(self.users.find({"role": "admin", "active": True}).sort("_id", 1).limit(1)), None))

    def list_users(self) -> list[dict[str, Any]]:
        rows = sorted(self.users.find({"active": True}), key=lambda r: r["username_key"])
        linked = [r["person_id"] for r in rows if r.get("person_id")]
        names = {p["_id"]: p["name"] for p in self.store.people.find({"_id": {"$in": linked}}, {"name": 1})}
        return [_user(r).public() | {"person_name": names.get(r.get("person_id"))} for r in rows]  # type: ignore[union-attr]

    def _validate(self, password: str | None, role: str | None, person_id: str | None, user_id: int | None) -> None:
        if password is not None and len(password) < self.cfg.password_min_length:
            raise ValueError(f"Password must be at least {self.cfg.password_min_length} characters")
        if role is not None and role not in ROLES:
            raise ValueError(f"Role must be one of: {', '.join(ROLES)}")
        if person_id:
            if self.store.get_person(person_id) is None:
                raise ValueError("Gallery person not found")
            other = self.users.find_one({"person_id": person_id, "active": True}, {"_id": 1})
            if other and other["_id"] != user_id:
                raise ValueError("That person is already linked to another user")

    def create_user(
        self,
        username: str,
        password: str,
        display_name: str | None = None,
        role: str = "staff",
        person_id: str | None = None,
    ) -> User:
        username = username.strip()
        if not username:
            raise ValueError("Username is required")
        self._validate(password, role, person_id, None)
        taken = ValueError(f"Username {username!r} is already taken")
        if self.users.count_documents({"username_key": _key(username)}, limit=1):
            raise taken
        uid = self.store.next_id("users")
        try:
            self.users.insert_one(
                {
                    "_id": uid,
                    "username": username,
                    "username_key": _key(username),
                    "display_name": (display_name or "").strip() or username,
                    "password_hash": hash_password(password, self.cfg.password_iterations),
                    "role": role,
                    "person_id": person_id or None,
                    "active": True,
                    "created_at": _iso(_now()),
                }
            )
        except DuplicateKeyError as exc:  # lost a race for the same username / person
            raise taken from exc
        return self.get_user(uid)  # type: ignore[return-value]

    def update_user(self, user_id: int, **fields: Any) -> User:
        """Update any of display_name, role, person_id ("" unlinks) or password; password change ends sessions."""
        if self.get_user(user_id) is None:
            raise KeyError(user_id)
        person_id = fields.get("person_id")
        self._validate(fields.get("password"), fields.get("role"), person_id or None, user_id)
        sets: dict[str, Any] = {}
        if fields.get("display_name"):
            sets["display_name"] = fields["display_name"].strip()
        if fields.get("role"):
            sets["role"] = fields["role"]
        if "person_id" in fields and person_id is not None:
            sets["person_id"] = person_id or None
        if fields.get("password"):
            sets["password_hash"] = hash_password(fields["password"], self.cfg.password_iterations)
        if sets:
            try:
                self.users.update_one({"_id": user_id}, {"$set": sets})
            except DuplicateKeyError as exc:
                raise ValueError("That person is already linked to another user") from exc
            if "password_hash" in sets:
                self.sessions.delete_many({"user_id": user_id})
        return self.get_user(user_id)  # type: ignore[return-value]

    def deactivate_user(self, user_id: int) -> bool:
        """Soft delete: keeps the audit trail, ends sessions, frees the username link to the gallery person."""
        res = self.users.update_one({"_id": user_id, "active": True}, {"$set": {"active": False, "person_id": None}})
        self.sessions.delete_many({"user_id": user_id})
        return res.modified_count > 0

    def active_admins(self) -> int:
        return self.users.count_documents({"role": "admin", "active": True})

    def bootstrap_admin(self) -> Path | None:
        """First start only: create ``admin`` with a random password written to a private local file."""
        if self.user_count():
            return None
        password = secrets.token_urlsafe(12)
        self.create_user("admin", password, "Administrator", role="admin")
        path = self.face.settings.data_dir / "initial_admin_credentials.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)  # owner-only from the first byte
        with os.fdopen(fd, "w") as fh:
            fh.write("Created on first start. Sign in, then delete this file.\n")
            fh.write(f"username: admin\npassword: {password}\n")
        return path

    # ------------------------------------------------------------------ audit + lockout
    def log(
        self,
        method: str,
        outcome: str,
        *,
        username: str | None = None,
        user_id: int | None = None,
        reason: str | None = None,
        score: float | None = None,
        client: str | None = None,
    ) -> None:
        self.login_events.insert_one(
            {
                "_id": self.store.next_id("login_events"),
                "ts": _iso(_now()),
                "method": method,
                "username": username,
                "user_id": user_id,
                "outcome": outcome,
                "reason": reason[:200] if reason else None,
                "score": None if score is None else round(float(score), 4),
                "client": client,
            }
        )

    def events(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.login_events.find().sort("_id", DESCENDING).limit(limit)
        return [{"id": r.pop("_id")} | r for r in rows]

    def recent_failures(self, method: str, *, username: str | None = None, client: str | None = None) -> int:
        since = _iso(_now() - timedelta(minutes=self.cfg.lock_window_minutes))
        flt: dict[str, Any] = {"outcome": "failed", "method": method, "ts": {"$gte": since}}
        if username is not None:
            flt["username"] = {"$regex": f"^{re.escape(username.strip())}$", "$options": "i"}
        if client is not None:
            flt["client"] = client
        return self.login_events.count_documents(flt)

    # ------------------------------------------------------------------ sessions
    def create_session(self, user: User, method: str) -> str:
        token, now = secrets.token_urlsafe(32), _now()
        self.sessions.insert_one(
            {
                "_id": _token_hash(token),
                "user_id": user.id,
                "method": method,
                "created_at": _iso(now),
                "expires_at": _iso(now + timedelta(hours=self.cfg.session_hours)),
            }
        )
        return token

    def session_user(self, token: str | None) -> tuple[User, str] | None:
        if not token:
            return None
        session = self.sessions.find_one({"_id": _token_hash(token), "expires_at": {"$gt": _iso(_now())}})
        user = self.get_user(session["user_id"]) if session else None
        return (user, session["method"]) if user else None  # type: ignore[index]

    def end_session(self, token: str | None) -> None:
        if token:
            self.sessions.delete_one({"_id": _token_hash(token)})

    # ------------------------------------------------------------------ password sign-in
    def password_login(self, username: str, password: str, client: str | None) -> User:
        if self.recent_failures("password", username=username) >= self.cfg.max_failed_per_user:
            self.log("password", "locked", username=username, reason="too many failed attempts", client=client)
            raise AuthError(429, f"Too many failed attempts. Try again in {self.cfg.lock_window_minutes} minutes.")
        row = self.users.find_one({"username_key": _key(username), "active": True})
        if row is None:
            verify_password(password, self._dummy_hash)  # equalise timing for unknown users
        if row is None or not verify_password(password, row["password_hash"]):
            self.log("password", "failed", username=username, reason="bad credentials", client=client)
            raise AuthError(401, "Invalid username or password.")
        user = _user(row)
        self.log("password", "success", username=user.username, user_id=user.id, client=client)  # type: ignore[union-attr]
        return user  # type: ignore[return-value]

    # ------------------------------------------------------------------ face sign-in
    def face_status(self) -> dict[str, Any]:
        """Public: lets the login page show or hide the face option. Contains no user data."""
        linked = self.users.distinct("person_id", {"active": True, "person_id": {"$type": "string"}})
        active = [p["_id"] for p in self.store.people.find({"_id": {"$in": linked}, "active": True}, {"_id": 1})]
        any_enrolled = bool(active) and self.store.samples.count_documents({"person_id": {"$in": active}}, limit=1) > 0
        return {
            "available": self.cfg.face_login and self.face.pipeline.ready,
            "any_enrolled": any_enrolled,
            "liveness": self.face.pipeline.liveness is not None and self.cfg.liveness.mode != "off",
        }

    def quality(self, img: np.ndarray) -> dict[str, Any]:
        if self.face.pipeline.detector is None:
            raise AuthError(503, "Face sign-in is not available: the face detector is not loaded.")
        return quality.analyze(img, self.face.pipeline.detect(img, self.cfg.detect_size), self.cfg.quality)

    def face_login(self, img: np.ndarray, client: str | None) -> tuple[User, float]:
        """Sign in by face. Every attempt's outcome and reason is also recorded (in memory) for Model insights."""
        t0 = time.perf_counter()
        info: dict[str, Any] = {}
        status = {401: "refused", 403: "off", 422: "framing", 429: "locked", 503: "unavailable"}
        try:
            user, score = self._face_login(img, client, info)
        except AuthError as exc:
            info.setdefault("outcome", status.get(exc.status, "error"))
            info.setdefault("explanation", exc.message)
            self._record_sign_in(t0, info)
            raise
        self._record_sign_in(t0, info)
        return user, score

    def _record_sign_in(self, t0: float, info: dict[str, Any]) -> None:
        ms = (time.perf_counter() - t0) * 1000
        metrics = self.face.pipeline.metrics
        metrics.record("request:sign_in", ms)
        key = (info["outcome"], info["explanation"]) if info["outcome"] in ("framing", "locked") else None
        metrics.add_decision("sign_in", info | {"ms": round(ms, 1)}, merge_key=key)

    def _face_login(self, img: np.ndarray, client: str | None, info: dict[str, Any]) -> tuple[User, float]:
        pipeline = self.face.pipeline
        if not self.cfg.face_login:
            raise AuthError(403, "Face sign-in is turned off.")
        if not pipeline.ready:
            raise AuthError(503, "Face sign-in is not available: recognition models are not loaded.")
        if self.recent_failures("face", client=client) >= self.cfg.max_failed_face_per_client:
            self.log("face", "locked", reason="too many failed face attempts", client=client)
            raise AuthError(
                429,
                f"Too many failed face attempts. Sign in with your password or wait {self.cfg.lock_window_minutes}"
                " minutes.",
            )

        # Detect + quality first and recognise only frames that pass: the login camera sends frames continuously,
        # so a badly framed frame costs one detection (no ArcFace) and returns the advice + face box at once.
        faces = pipeline.detect(img, self.cfg.detect_size)
        q = quality.analyze(img, faces, self.cfg.quality)
        if not q["ok"]:  # framing problems are guidance, not failed attempts (and not logged: one per frame)
            raise AuthError(422, q["advice"][0], quality=q)
        face = next(f for f in faces if f.score >= self.cfg.quality.min_det_score)
        pipeline.embed(img, [face])

        lv = pipeline.check_liveness(img, face.bbox) if self.cfg.liveness.mode != "off" else None
        lv_note = f"liveness {lv['score']}" if lv else "liveness unavailable"
        if lv and not lv["real"] and self.cfg.liveness.mode == "enforce":
            info["outcome"], info["explanation"] = "liveness", f"Liveness check failed ({lv_note})."
            self.log("face", "failed", reason=f"spoof suspected ({lv_note})", client=client)
            raise AuthError(401, "Liveness check failed. Use your live face — photos and screens aren't accepted.")

        with pipeline.metrics.timer("match"):
            res = self.face.matcher.identify(face.embeddings, self.cfg.face_mode, self.cfg.face_threshold)
        mode = self.face.matcher.effective_mode(pipeline.model_names, self.cfg.face_mode)
        info.update(self.face.decision_record(face, res, mode) | {"liveness": lv_note})
        user, created = None, False
        if res.status == "match" and res.person_id:
            # Every enrolled person may sign in by face; the first time creates their staff login. To stop someone,
            # mark the person inactive (never matched) — removing the login only unlinks it, so it comes back.
            user = _user(self.users.find_one({"person_id": res.person_id, "active": True}))
            if user is None:
                user, created = self.account_for_person(res.person_id), True
        if user is None:
            why = f"{res.status}" if res.status != "match" else "matched person has no linked account"
            self.log("face", "failed", reason=f"{why}; {lv_note}", score=res.score, client=client)
            raise AuthError(401, "Face not recognised. Try again or sign in with your password.")
        note = f"{lv_note}; staff account created on first face sign-in" if created else lv_note
        if self._should_learn(res.score, lv):
            try:
                if self.face.learn_from_sign_in(res.person_id, face):
                    note += "; learned"
            except Exception as exc:  # noqa: BLE001 - learning is a bonus; it must never fail a valid sign-in
                log.warning("Could not learn from sign-in: %s", exc)
        self.log(
            "face", "success", username=user.username, user_id=user.id, reason=note, score=res.score, client=client
        )
        info["outcome"] = "signed_in"
        info["learned"] = "learned" in note
        info["explanation"] = (
            f"Signed in as {user.username}. "
            + info["explanation"]
            + (" This frame was also learned (score ≥ the learning bar)." if info["learned"] else "")
        )
        return user, res.score

    def _should_learn(self, score: float, lv: dict | None) -> bool:
        """Learn only from sign-ins far above the threshold, and never from a frame liveness doubts."""
        cfg = self.cfg.adaptive
        return cfg.enabled and score >= cfg.min_score and (lv is None or bool(lv.get("real")))
