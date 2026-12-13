"""Teacher-owned classes and device sessions for classroom access (#1236).

A class belongs to a signed-in teacher account (`users.py`). Students have no account: they
exchange a join credential (a long link token or a short typed code) for a device-bound
session token, and that token, not the code, authorizes lesson routes. A seat is one live
device session. Only an optional nickname is stored about a student.

Session tokens are random and stored only as SHA-256 digests, so a copy of the database cannot
be replayed as a cookie. The link token and the short code are stored as they are, because the
teacher page shows them back; the short code is low-entropy by design and is protected by rate
limits and expiry, not secrecy.

The store keeps its own tables in the user database file (or in memory when none is set), and
does not touch `PRAGMA user_version`, so it cannot disturb the user schema's migrations.
"""

from __future__ import annotations

import hashlib
import os
import secrets
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

# No 0/O, 1/I/L, 2/Z, 5/S or 8/B: easy to misread on a projector or mistype on a phone.
CODE_ALPHABET = "ACDEFGHJKMNPQRTUVWXY3467"
CODE_LENGTH = 6
CODE_TTL = timedelta(hours=24)
AUDIT_LIMIT = 200  # most recent audit entries a teacher request returns
DEFAULT_CLASS_TTL = timedelta(days=120)
MAX_SEAT_CAP = 500
MAX_NAME_LEN = 100
MAX_NICKNAME_LEN = 30
MAX_CLASSES_PER_TEACHER = 20


class ClassError(Exception):
    """A refusal with a message that is safe to show a teacher or student."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.isoformat()


def _digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def new_short_code() -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


def normalize_code(raw: str) -> str:
    """Uppercase and drop spaces and dashes, so '  ab-cd ef ' types the same as 'ABCDEF'."""
    return "".join(ch for ch in raw.upper() if ch not in " -")


def can_own_classes(user_id: int) -> bool:
    """Whether this teacher account may hold classes. Every signed-in account may today; payment
    (#560) will gate it here, with one change, once a class entitlement exists."""
    return user_id > 0


@dataclass(frozen=True)
class ClassRecord:
    id: str
    user_id: int
    name: str
    seat_cap: int
    short_code: str
    code_expires_at: str
    joining_open: bool
    expires_at: str
    closed: bool
    link_token: str
    expired: bool


@dataclass(frozen=True)
class SessionRecord:
    id: str
    class_id: str
    nickname: str | None
    created_at: str


class ClassStore:
    """SQLite-backed classes, sessions and audit log. One connection plus a lock."""

    def __init__(self, path: str | None = None) -> None:
        self._lock = threading.Lock()
        if path:
            resolved = os.path.realpath(path)
            os.makedirs(os.path.dirname(resolved) or ".", exist_ok=True)
            fresh = not os.path.exists(resolved)
            self._conn = sqlite3.connect(resolved, check_same_thread=False)
            if fresh:
                # Shares the user database's file, whichever store opens it first: owner-only.
                os.chmod(resolved, 0o600)
        else:
            self._conn = sqlite3.connect(":memory:", check_same_thread=False)
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS classes(
                    id TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    seat_cap INTEGER NOT NULL,
                    short_code TEXT NOT NULL,
                    code_expires_at TEXT NOT NULL,
                    joining_open INTEGER NOT NULL DEFAULT 1,
                    expires_at TEXT NOT NULL,
                    closed INTEGER NOT NULL DEFAULT 0,
                    link_token TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_classes_user ON classes(user_id);
                CREATE INDEX IF NOT EXISTS idx_classes_code ON classes(short_code);
                CREATE TABLE IF NOT EXISTS class_sessions(
                    id TEXT PRIMARY KEY,
                    class_id TEXT NOT NULL REFERENCES classes(id),
                    token_hash TEXT NOT NULL UNIQUE,
                    nickname TEXT,
                    created_at TEXT NOT NULL,
                    revoked INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_class_sessions_class ON class_sessions(class_id);
                CREATE TABLE IF NOT EXISTS class_audit(
                    id INTEGER PRIMARY KEY,
                    class_id TEXT NOT NULL,
                    at TEXT NOT NULL,
                    event TEXT NOT NULL,
                    detail TEXT
                );
                """
            )
            self._conn.commit()

    # -- helpers --------------------------------------------------------------------------

    _COLUMNS = (
        "id, user_id, name, seat_cap, short_code, code_expires_at, joining_open, expires_at, closed, link_token"
    )

    @staticmethod
    def _record(row: tuple) -> ClassRecord:
        return ClassRecord(
            id=row[0], user_id=row[1], name=row[2], seat_cap=row[3], short_code=row[4],
            code_expires_at=row[5], joining_open=bool(row[6]), expires_at=row[7], closed=bool(row[8]),
            link_token=row[9], expired=row[7] <= _iso(_now()),
        )

    def _audit(self, class_id: str, event: str, detail: str | None = None) -> None:
        self._conn.execute(
            "INSERT INTO class_audit(class_id, at, event, detail) VALUES (?, ?, ?, ?)",
            (class_id, _iso(_now()), event, detail),
        )

    def _unused_code(self) -> str:
        """A short code no live class holds, so a code names one class. Caller holds the lock."""
        now = _iso(_now())
        for _ in range(50):
            code = new_short_code()
            clash = self._conn.execute(
                "SELECT 1 FROM classes WHERE short_code = ? AND code_expires_at > ? AND closed = 0",
                (code, now),
            ).fetchone()
            if clash is None:
                return code
        raise ClassError("could not make a join code; try again", 503)

    # -- teacher side ---------------------------------------------------------------------

    def create_class(self, user_id: int, name: str, seat_cap: int, ttl: timedelta = DEFAULT_CLASS_TTL) -> ClassRecord:
        name = name.strip()
        if not name or len(name) > MAX_NAME_LEN:
            raise ClassError(f"class name must be 1-{MAX_NAME_LEN} characters")
        if isinstance(seat_cap, bool) or not isinstance(seat_cap, int) or not 1 <= seat_cap <= MAX_SEAT_CAP:
            raise ClassError(f"seat cap must be a whole number from 1 to {MAX_SEAT_CAP}")
        now = _now()
        with self._lock:
            owned = self._conn.execute(
                "SELECT COUNT(*) FROM classes WHERE user_id = ? AND closed = 0 AND expires_at > ?",
                (user_id, _iso(now)),
            ).fetchone()[0]
            if owned >= MAX_CLASSES_PER_TEACHER:
                raise ClassError(f"at most {MAX_CLASSES_PER_TEACHER} open classes per teacher", 409)
            class_id = secrets.token_urlsafe(9)
            self._conn.execute(
                "INSERT INTO classes(id, user_id, name, seat_cap, short_code, code_expires_at, expires_at, "
                "link_token, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (class_id, user_id, name, seat_cap, self._unused_code(), _iso(now + CODE_TTL),
                 _iso(now + ttl), secrets.token_urlsafe(32), _iso(now)),
            )
            self._audit(class_id, "created", f"cap={seat_cap}")
            self._conn.commit()
        return self.owned_class(user_id, class_id)

    def list_classes(self, user_id: int) -> list[ClassRecord]:
        with self._lock:
            rows = self._conn.execute(
                f"SELECT {self._COLUMNS} FROM classes WHERE user_id = ? AND closed = 0 ORDER BY created_at, id",
                (user_id,),
            ).fetchall()
        return [self._record(row) for row in rows]

    def seats_used(self, user_id: int) -> dict[str, int]:
        """Live sessions per class for this teacher's classes, in one query."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT c.id, COUNT(s.id) FROM classes c LEFT JOIN class_sessions s "
                "ON s.class_id = c.id AND s.revoked = 0 WHERE c.user_id = ? AND c.closed = 0 GROUP BY c.id",
                (user_id,),
            ).fetchall()
        return dict(rows)

    def _owned_locked(self, user_id: int, class_id: str, live: bool) -> ClassRecord:
        """`owned_class` for a caller already holding the lock, so a check and the write that
        depends on it cannot be separated by another request."""
        row = self._conn.execute(
            f"SELECT {self._COLUMNS} FROM classes WHERE id = ? AND user_id = ?", (class_id, user_id)
        ).fetchone()
        if row is None:
            raise ClassError("no such class", 404)
        record = self._record(row)
        if live and record.closed:
            raise ClassError("this class is closed", 409)
        if live and record.expired:
            raise ClassError("this class has ended; close it and make a new one", 409)
        return record

    def owned_class(self, user_id: int, class_id: str, *, live: bool = False) -> ClassRecord:
        """The class if this teacher owns it. Someone else's class is reported as missing. With
        `live`, a closed or expired class is refused too, so it cannot be changed again."""
        with self._lock:
            return self._owned_locked(user_id, class_id, live)

    def rotate_code(self, user_id: int, class_id: str) -> ClassRecord:
        """A fresh short code with a fresh expiry. The old code stops working; sessions stay."""
        with self._lock:
            self._owned_locked(user_id, class_id, True)
            self._conn.execute(
                "UPDATE classes SET short_code = ?, code_expires_at = ? WHERE id = ?",
                (self._unused_code(), _iso(_now() + CODE_TTL), class_id),
            )
            self._audit(class_id, "code_rotated")
            self._conn.commit()
        return self.owned_class(user_id, class_id)

    def set_joining(self, user_id: int, class_id: str, open_: bool) -> ClassRecord:
        with self._lock:
            self._owned_locked(user_id, class_id, True)
            self._conn.execute("UPDATE classes SET joining_open = ? WHERE id = ?", (int(open_), class_id))
            self._audit(class_id, "joining_open" if open_ else "joining_paused")
            self._conn.commit()
        return self.owned_class(user_id, class_id)

    def close_class(self, user_id: int, class_id: str) -> None:
        """End the class: no new joins and every session stops authorizing. An expired class can
        still be closed, which removes it from the teacher's list."""
        with self._lock:
            if self._owned_locked(user_id, class_id, False).closed:
                raise ClassError("this class is already closed", 409)
            self._conn.execute("UPDATE classes SET closed = 1, joining_open = 0 WHERE id = ?", (class_id,))
            self._conn.execute("UPDATE class_sessions SET revoked = 1 WHERE class_id = ?", (class_id,))
            self._audit(class_id, "closed")
            self._conn.commit()

    def list_sessions(self, user_id: int, class_id: str) -> list[SessionRecord]:
        self.owned_class(user_id, class_id)
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, class_id, nickname, created_at FROM class_sessions "
                "WHERE class_id = ? AND revoked = 0 ORDER BY created_at, id",
                (class_id,),
            ).fetchall()
        return [SessionRecord(*row) for row in rows]

    def remove_session(self, user_id: int, class_id: str, session_id: str) -> None:
        with self._lock:
            self._owned_locked(user_id, class_id, True)
            done = self._conn.execute(
                "UPDATE class_sessions SET revoked = 1 WHERE id = ? AND class_id = ? AND revoked = 0",
                (session_id, class_id),
            ).rowcount
            if not done:
                raise ClassError("no such student session", 404)
            self._audit(class_id, "session_removed", session_id)
            self._conn.commit()

    def audit_log(self, user_id: int, class_id: str) -> list[dict]:
        self.owned_class(user_id, class_id)
        with self._lock:
            rows = self._conn.execute(
                "SELECT at, event, detail FROM class_audit WHERE class_id = ? ORDER BY id DESC LIMIT ?",
                (class_id, AUDIT_LIMIT),
            ).fetchall()
        return [{"at": at, "event": event, "detail": detail} for at, event, detail in reversed(rows)]

    # -- student side ---------------------------------------------------------------------

    def _joinable_locked(self, credential: str) -> ClassRecord | None:
        """The open class a link token or short code names, or None. Both failure modes (no such
        credential, a class that isn't taking joins) look the same to the caller. The caller
        holds the lock, so what it reads stays true until it has inserted its session."""
        now = _iso(_now())
        row = self._conn.execute(
            f"SELECT {self._COLUMNS} FROM classes WHERE link_token = ?", (credential,)
        ).fetchone()
        via_code = False
        if row is None:
            via_code = True
            row = self._conn.execute(
                f"SELECT {self._COLUMNS} FROM classes WHERE short_code = ? AND code_expires_at > ? "
                "AND closed = 0",
                (normalize_code(credential), now),
            ).fetchone()
        if row is None:
            return None
        record = self._record(row)
        # Codes are compared in constant time as a belt on top of the indexed lookup.
        expected = record.short_code if via_code else record.link_token
        given = normalize_code(credential) if via_code else credential
        if not secrets.compare_digest(expected.encode(), given.encode()):
            return None
        if record.closed or not record.joining_open or record.expired:
            return None
        return record

    def join(
        self, credential: str, nickname: str | None, current_token: str | None = None,
    ) -> tuple[str, SessionRecord, ClassRecord]:
        """Trade a link token or short code for a device session. Returns the secret session
        token (shown once, never stored), its record and the class. A device that already holds
        a live session in this class keeps it instead of taking a second seat."""
        nickname = (nickname or "").strip()[:MAX_NICKNAME_LEN] or None
        token = secrets.token_urlsafe(32)
        session_id = secrets.token_urlsafe(9)
        created = _iso(_now())
        # Validation, the seat count and the insert are one critical section, so a pause, close,
        # rotation or expiry cannot land between them and leave a seat in a class that refused it.
        with self._lock:
            record = self._joinable_locked(credential)
            if record is None:
                raise ClassError("that code or link doesn't work; ask your teacher for a new one", 404)
            held = self._held_session_locked(current_token, record.id)
            if held is not None:
                return current_token or "", held, record
            taken = self._conn.execute(
                "SELECT COUNT(*) FROM class_sessions WHERE class_id = ? AND revoked = 0", (record.id,)
            ).fetchone()[0]
            if taken >= record.seat_cap:
                self._audit(record.id, "join_refused_full")
                self._conn.commit()
                raise ClassError(f"this class is full ({record.seat_cap} seats); ask your teacher", 409)
            self._conn.execute(
                "INSERT INTO class_sessions(id, class_id, token_hash, nickname, created_at) VALUES (?, ?, ?, ?, ?)",
                (session_id, record.id, _digest(token), nickname, created),
            )
            self._conn.commit()
        return token, SessionRecord(session_id, record.id, nickname, created), record

    def _held_session_locked(self, token: str | None, class_id: str) -> SessionRecord | None:
        """The live session this cookie value holds in `class_id`, if it holds one."""
        if not token:
            return None
        row = self._conn.execute(
            "SELECT id, class_id, nickname, created_at FROM class_sessions "
            "WHERE token_hash = ? AND class_id = ? AND revoked = 0",
            (_digest(token), class_id),
        ).fetchone()
        return None if row is None else SessionRecord(*row)

    def session_for_token(self, token: str | None) -> tuple[SessionRecord, ClassRecord] | None:
        """The live session behind a cookie value, or None once it is revoked or its class has
        closed or expired."""
        if not token:
            return None
        columns = ", ".join(f"c.{name.strip()}" for name in self._COLUMNS.split(","))
        with self._lock:
            row = self._conn.execute(
                f"SELECT s.id, s.class_id, s.nickname, s.created_at, {columns} "
                "FROM class_sessions s JOIN classes c ON c.id = s.class_id "
                "WHERE s.token_hash = ? AND s.revoked = 0",
                (_digest(token),),
            ).fetchone()
        if row is None:
            return None
        record = self._record(row[4:])
        if record.closed or record.expired:
            return None
        return SessionRecord(*row[:4]), record


_shared: ClassStore | None = None
_shared_lock = threading.Lock()


def shared_store() -> ClassStore:
    """This process's one class store, in the user database file when one is configured so that
    classes and sessions survive a restart."""
    global _shared
    with _shared_lock:
        if _shared is None:
            _shared = ClassStore(os.environ.get("MANTLE_BLOOM_USER_DB_PATH", "").strip() or None)
        return _shared
