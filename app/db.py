"""SQLite storage.

Three guarantees are enforced by the database itself, not only by Python code:
  * an imported transaction can never be modified or deleted;
  * decisions and audit entries are append-only;
  * an alert cannot change status without a decision signed by a human user.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

PERSISTENT = """
CREATE TABLE IF NOT EXISTS users(
  username TEXT PRIMARY KEY, display_name TEXT NOT NULL,
  role TEXT NOT NULL CHECK(role IN ('viewer','analyst','officer','admin')),
  salt TEXT NOT NULL, password_hash TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(
  token_hash TEXT PRIMARY KEY, username TEXT NOT NULL REFERENCES users(username),
  csrf TEXT NOT NULL, expires_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS config_versions(
  version INTEGER PRIMARY KEY AUTOINCREMENT, config_json TEXT NOT NULL,
  changed_by TEXT NOT NULL, comment TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audit_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, actor TEXT NOT NULL,
  actor_type TEXT NOT NULL CHECK(actor_type IN ('human','system','ai')),
  action TEXT NOT NULL, entity TEXT NOT NULL, detail_json TEXT NOT NULL,
  prev_hash TEXT NOT NULL, hash TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_log
  BEGIN SELECT RAISE(ABORT,'audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_log
  BEGIN SELECT RAISE(ABORT,'audit log is append-only'); END;
"""

CASE_DATA = """
CREATE TABLE IF NOT EXISTS customers(
  customer_id TEXT PRIMARY KEY, name TEXT, customer_type TEXT, segment TEXT,
  country TEXT, accounts TEXT NOT NULL DEFAULT '', account_currency TEXT,
  activity TEXT, source_of_funds TEXT, expected_monthly_volume_eur REAL,
  expected_countries TEXT, kyc_last_review TEXT,
  has_profile INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS batches(
  id INTEGER PRIMARY KEY AUTOINCREMENT, filename TEXT NOT NULL, sha256 TEXT NOT NULL,
  uploaded_by TEXT NOT NULL, created_at TEXT NOT NULL, rows_total INTEGER NOT NULL,
  rows_accepted INTEGER NOT NULL, rows_rejected INTEGER NOT NULL, issues_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS transactions(
  transaction_id TEXT PRIMARY KEY, customer_id TEXT NOT NULL REFERENCES customers(customer_id),
  booked_at TEXT NOT NULL, amount REAL NOT NULL CHECK(amount>0), currency TEXT NOT NULL,
  sender_account TEXT NOT NULL, beneficiary_account TEXT NOT NULL,
  origin_country TEXT NOT NULL, destination_country TEXT NOT NULL,
  transaction_type TEXT NOT NULL, description TEXT NOT NULL,
  batch_id INTEGER NOT NULL REFERENCES batches(id),
  raw_json TEXT NOT NULL, raw_sha256 TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_tx_customer ON transactions(customer_id, booked_at);
CREATE TRIGGER IF NOT EXISTS tx_no_update BEFORE UPDATE ON transactions
  BEGIN SELECT RAISE(ABORT,'imported transactions are immutable'); END;
CREATE TRIGGER IF NOT EXISTS tx_no_delete BEFORE DELETE ON transactions
  BEGIN SELECT RAISE(ABORT,'imported transactions are immutable'); END;
CREATE TABLE IF NOT EXISTS alerts(
  id TEXT PRIMARY KEY, customer_id TEXT NOT NULL REFERENCES customers(customer_id),
  pattern TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'Open', score INTEGER NOT NULL,
  category TEXT NOT NULL, score_json TEXT NOT NULL, indicators_json TEXT NOT NULL,
  txn_ids_json TEXT NOT NULL, amount_eur REAL NOT NULL,
  window_start TEXT NOT NULL, window_end TEXT NOT NULL,
  evidence_status TEXT NOT NULL, missing_json TEXT NOT NULL,
  escalation_reasons_json TEXT NOT NULL, fingerprint TEXT NOT NULL,
  config_version INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  last_decision_id INTEGER);
CREATE TABLE IF NOT EXISTS decisions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, alert_id TEXT NOT NULL REFERENCES alerts(id),
  action TEXT NOT NULL, from_status TEXT NOT NULL, to_status TEXT NOT NULL,
  rationale TEXT NOT NULL CHECK(length(rationale)>=15),
  username TEXT NOT NULL REFERENCES users(username), role TEXT NOT NULL,
  created_at TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS decision_no_update BEFORE UPDATE ON decisions
  BEGIN SELECT RAISE(ABORT,'decisions are append-only'); END;
CREATE TRIGGER IF NOT EXISTS decision_no_delete BEFORE DELETE ON decisions
  BEGIN SELECT RAISE(ABORT,'decisions are append-only'); END;
CREATE TRIGGER IF NOT EXISTS alert_starts_open BEFORE INSERT ON alerts WHEN NEW.status<>'Open'
  BEGIN SELECT RAISE(ABORT,'a new alert must be Open'); END;
CREATE TRIGGER IF NOT EXISTS status_needs_human BEFORE UPDATE OF status ON alerts
  WHEN NEW.status<>OLD.status AND NOT EXISTS(
    SELECT 1 FROM decisions d WHERE d.id=NEW.last_decision_id AND d.alert_id=OLD.id
      AND d.from_status=OLD.status AND d.to_status=NEW.status
      AND d.id IS NOT OLD.last_decision_id)
  BEGIN SELECT RAISE(ABORT,'status change requires a human decision'); END;
CREATE TABLE IF NOT EXISTS documents(
  id INTEGER PRIMARY KEY AUTOINCREMENT, alert_id TEXT NOT NULL REFERENCES alerts(id),
  filename TEXT NOT NULL, sha256 TEXT NOT NULL, pages INTEGER NOT NULL, text TEXT NOT NULL,
  flags_json TEXT NOT NULL, uploaded_by TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS analyses(
  id INTEGER PRIMARY KEY AUTOINCREMENT, alert_id TEXT NOT NULL REFERENCES alerts(id),
  origin TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL,
  requested_by TEXT NOT NULL, evidence_sha256 TEXT NOT NULL, evidence_json TEXT NOT NULL,
  output_json TEXT NOT NULL, validation_json TEXT NOT NULL, created_at TEXT NOT NULL);
"""

CASE_TABLES = ["analyses", "documents", "decisions", "alerts", "transactions", "batches", "customers"]


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init(conn: sqlite3.Connection) -> None:
    conn.executescript(PERSISTENT + CASE_DATA)


@contextmanager
def write(conn: sqlite3.Connection):
    """One atomic write. A decision and its audit entry succeed or fail together."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def clear_case_data(conn: sqlite3.Connection) -> None:
    """Demo reset: rebuild the case tables. The audit log is deliberately kept."""
    conn.execute("PRAGMA foreign_keys=OFF")
    try:
        with write(conn):
            for table in CASE_TABLES:
                conn.execute(f"DROP TABLE IF EXISTS {table}")
    finally:
        conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(CASE_DATA)
