"""Demo access control: four roles, scrypt password hashes, server-side sessions."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

PERMISSIONS: dict[str, set[str]] = {
    "viewer": {"read"},
    "analyst": {"read", "ingest", "analyse", "decide"},
    "officer": {"read", "ingest", "analyse", "decide", "officer_decide"},
    # Segregation of duties: whoever tunes the rules does not decide cases.
    "admin": {"read", "configure", "reset"},
}
DEMO_USERS = [("viewer", "Vera Lind (audit)", "viewer"),
              ("analyst", "Adam Reyes (analyst)", "analyst"),
              ("officer", "Olivia Kern (compliance officer)", "officer"),
              ("admin", "Marc Vidal (administrator)", "admin")]


@dataclass(frozen=True)
class User:
    username: str
    display_name: str
    role: str
    csrf: str = ""

    def can(self, permission: str) -> bool:
        return permission in PERMISSIONS[self.role]


def _hash(password: str, salt: str) -> str:
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1).hex()


def set_demo_password(conn: sqlite3.Connection, password: str) -> None:
    if len(password) < 10:
        raise ValueError("SENTINEL_DEMO_PASSWORD must have at least 10 characters.")
    for username, name, role in DEMO_USERS:
        salt = secrets.token_hex(16)
        conn.execute(
            "INSERT INTO users VALUES(?,?,?,?,?) ON CONFLICT(username) DO UPDATE SET "
            "salt=excluded.salt, password_hash=excluded.password_hash",
            (username, name, role, salt, _hash(password, salt)))


class LoginLimiter:
    """Blocks an account for five minutes after five wrong passwords."""

    def __init__(self, attempts: int = 5, seconds: int = 300):
        self.attempts, self.seconds = attempts, seconds
        self._failures: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def blocked(self, key: str) -> bool:
        with self._lock:
            recent = [t for t in self._failures.get(key, []) if time.monotonic() - t < self.seconds]
            if recent:
                self._failures[key] = recent
            else:
                self._failures.pop(key, None)
            return len(recent) >= self.attempts

    def fail(self, key: str) -> None:
        with self._lock:
            self._failures.setdefault(key, []).append(time.monotonic())

    def clear(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)


def check_password(conn: sqlite3.Connection, username: str, password: str) -> User | None:
    row = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
    salt = row["salt"] if row else "00" * 16
    computed = _hash(password, salt)  # same work whether or not the user exists
    if row and hmac.compare_digest(computed, row["password_hash"]):
        return User(row["username"], row["display_name"], row["role"])
    return None


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def open_session(conn: sqlite3.Connection, user: User, hours: int) -> tuple[str, str]:
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
    now = datetime.now(timezone.utc)
    conn.execute("DELETE FROM sessions WHERE expires_at<?", (now.isoformat(),))
    conn.execute("INSERT INTO sessions VALUES(?,?,?,?)",
                 (_token_hash(token), user.username, csrf, (now + timedelta(hours=hours)).isoformat()))
    return token, csrf


def session_user(conn: sqlite3.Connection, token: str | None) -> User | None:
    if not token:
        return None
    row = conn.execute(
        "SELECT u.*, s.csrf FROM sessions s JOIN users u USING(username) "
        "WHERE s.token_hash=? AND s.expires_at>?",
        (_token_hash(token), datetime.now(timezone.utc).isoformat())).fetchone()
    return User(row["username"], row["display_name"], row["role"], row["csrf"]) if row else None


def close_session(conn: sqlite3.Connection, token: str) -> None:
    conn.execute("DELETE FROM sessions WHERE token_hash=?", (_token_hash(token),))
