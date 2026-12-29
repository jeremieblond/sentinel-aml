"""Append-only audit trail. Each entry contains the hash of the previous one, so
editing or removing an old entry breaks every later hash and becomes visible."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone

GENESIS = "0" * 64


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _digest(prev: str, *parts: str) -> str:
    return hashlib.sha256(json.dumps([prev, *parts], ensure_ascii=False).encode()).hexdigest()


def record(conn: sqlite3.Connection, actor: str, actor_type: str, action: str,
           entity: str, detail: dict | None = None) -> None:
    last = conn.execute("SELECT hash FROM audit_log ORDER BY id DESC LIMIT 1").fetchone()
    prev = last["hash"] if last else GENESIS
    at, body = now(), json.dumps(detail or {}, ensure_ascii=False, sort_keys=True)
    conn.execute(
        "INSERT INTO audit_log(at,actor,actor_type,action,entity,detail_json,prev_hash,hash)"
        " VALUES(?,?,?,?,?,?,?,?)",
        (at, actor, actor_type, action, entity, body, prev,
         _digest(prev, at, actor, actor_type, action, entity, body)))


def verify(conn: sqlite3.Connection) -> dict:
    prev, count = GENESIS, 0
    for row in conn.execute("SELECT * FROM audit_log ORDER BY id"):
        expected = _digest(prev, row["at"], row["actor"], row["actor_type"], row["action"],
                           row["entity"], row["detail_json"])
        if row["prev_hash"] != prev or row["hash"] != expected:
            return {"valid": False, "entries": count, "first_bad_entry": row["id"]}
        prev, count = row["hash"], count + 1
    return {"valid": True, "entries": count, "first_bad_entry": None}
