"""Application state: settings, active configuration, start-up and demo data."""
from __future__ import annotations

import json
import secrets
import sqlite3

from . import audit, auth, db, ingestion
from .ai import assistant
from .detection import engine
from .rules_config import DetectionConfig, load_default
from .settings import Settings


class Service:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.default_config = load_default(settings.config_path)
        self.limiter = auth.LoginLimiter()

    def connect(self) -> sqlite3.Connection:
        return db.connect(self.settings.db_path)

    # -- configuration ------------------------------------------------------------
    def config(self, conn: sqlite3.Connection) -> tuple[DetectionConfig, int]:
        row = conn.execute("SELECT * FROM config_versions ORDER BY version DESC LIMIT 1").fetchone()
        return DetectionConfig.model_validate_json(row["config_json"]), row["version"]

    def save_config(self, conn: sqlite3.Connection, config: DetectionConfig, username: str, comment: str) -> int:
        return conn.execute(
            "INSERT INTO config_versions(config_json,changed_by,comment,created_at) VALUES(?,?,?,?)",
            (config.model_dump_json(), username, comment, audit.now())).lastrowid

    # -- detection ----------------------------------------------------------------
    def run_detection(self, conn: sqlite3.Connection, actor: str) -> dict:
        config, version = self.config(conn)
        with db.write(conn):
            result = engine.detect(conn, config, version, actor)
        changed = result["created"] + result["refreshed"]
        assistant.brief_all(conn, changed, self.settings, config.fx_to_eur, actor)
        return result

    def auto_analyse(self, alert_ids: list[str], actor: str) -> None:
        """Optional background LLM pass over new alerts (AI_AUTO_ANALYSE=true)."""
        conn = self.connect()
        try:
            config, _ = self.config(conn)
            assistant.brief_all(conn, alert_ids, self.settings, config.fx_to_eur, actor, use_llm=True)
        finally:
            conn.close()

    # -- start-up -----------------------------------------------------------------
    def start(self) -> str | None:
        """Prepare the database. Returns a newly generated demo password, if any."""
        conn = self.connect()
        generated = None
        try:
            db.init(conn)
            users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            password = self.settings.demo_password
            if not password and not users:
                password = generated = secrets.token_urlsafe(9)
            if password:
                with db.write(conn):
                    auth.set_demo_password(conn, password)
            if generated:
                path = self.settings.db_path.parent / "demo_password.txt"
                path.write_text(generated + "\n", encoding="utf-8")
                path.chmod(0o600)
            if not conn.execute("SELECT 1 FROM config_versions").fetchone():
                with db.write(conn):
                    self.save_config(conn, self.default_config, "system", "Defaults from config/detection.yaml")
                    audit.record(conn, "system", "system", "config_loaded", "config", {"version": 1})
            empty = not conn.execute("SELECT 1 FROM transactions LIMIT 1").fetchone()
            if self.settings.seed_demo and empty:
                self.load_demo(conn, "system")
        finally:
            conn.close()
        return generated

    def load_demo(self, conn: sqlite3.Connection, actor: str) -> dict:
        data = self.settings.data_dir
        config, _ = self.config(conn)
        with db.write(conn):
            profiles = ingestion.import_customers(conn, (data / "customers.csv").read_bytes(),
                                                  self.settings.max_upload_rows)
            report = ingestion.validate_transactions(
                conn, (data / "transactions.csv").read_bytes(), "transactions.csv",
                set(config.fx_to_eur), self.settings.max_upload_rows)
            if report.rejected_lines or profiles["rejected"]:
                raise RuntimeError("The demo files in data/ are damaged. Run scripts/generate_data.py.")
            ingestion.import_transactions(conn, report, actor)
            audit.record(conn, actor, "system" if actor == "system" else "human", "demo_data_loaded",
                         "transactions", {"rows": len(report.rows), "sha256": report.sha256})
        return self.run_detection(conn, actor)

    def reset(self, conn: sqlite3.Connection, username: str, seed: bool) -> None:
        db.clear_case_data(conn)
        with db.write(conn):
            audit.record(conn, username, "human", "demo_reset", "case data", {"demo_data_reloaded": seed})
        if seed:
            self.load_demo(conn, username)

    # -- shared read helper -------------------------------------------------------
    @staticmethod
    def alert_row(row: sqlite3.Row) -> dict:
        return {"id": row["id"], "customer_id": row["customer_id"], "customer": row["name"],
                "pattern": row["pattern"], "status": row["status"], "score": row["score"],
                "category": row["category"], "amount_eur": row["amount_eur"],
                "window_start": row["window_start"], "window_end": row["window_end"],
                "evidence_status": row["evidence_status"],
                "escalation_reasons": json.loads(row["escalation_reasons_json"]),
                "updated_at": row["updated_at"]}
