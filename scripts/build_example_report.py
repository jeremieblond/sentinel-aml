"""Rebuilds docs/example_report/ from the demo dataset.

    python scripts/build_example_report.py

The two AI answers in tests/fixtures/ were written by Claude (Opus 5.6) from the exact
evidence files that this application produces. They are replayed here through the real
provider code, the validator and the policy, in place of a live API call, so that the
example can be rebuilt without a key.
"""
from __future__ import annotations

import json
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import audit, db, documents, guard, ingestion, reports, workflow  # noqa: E402
from app.ai import assistant  # noqa: E402
from app.auth import User  # noqa: E402
from app.service import Service  # noqa: E402
from app.settings import Settings  # noqa: E402

OUT = ROOT / "docs" / "example_report"
ANALYST = User("analyst", "Adam Reyes (analyst)", "analyst")
DECISIONS = {
    "b": ("request_information", "The invoice explains the payment to AE but not the 14 incoming transfers. "
                                 "Sales documents and sender identities requested from the customer."),
    "d": ("escalate", "Two payment references try to influence the review and no document supports the payments. "
                      "Passed to the compliance officer."),
}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        service = Service(Settings(db_path=Path(folder) / "x.db", demo_password="example-only-123"))
        service.start()
        conn = service.connect()
        config, _ = service.config(conn)
        llm = replace(service.settings, ai_provider="anthropic", ai_api_key="not-used",
                      ai_model="claude-opus-5-6 (recorded answer)")
        for letter, customer in (("b", "C-1002"), ("d", "C-1004")):
            alert = conn.execute("SELECT id FROM alerts WHERE customer_id=?", (customer,)).fetchone()["id"]
            if letter == "b":
                content = (ROOT / "data/scenarios/sample_invoice.pdf").read_bytes()
                text, pages = documents.extract_pdf(content)
                sha = ingestion.hashlib.sha256(content).hexdigest()
                with db.write(conn):
                    conn.execute("INSERT INTO documents(alert_id,filename,sha256,pages,text,flags_json,uploaded_by,"
                                 "created_at) VALUES(?,?,?,?,?,?,?,?)", (alert, "sample_invoice.pdf", sha, pages, text,
                                                                         json.dumps(guard.scan(text)), "analyst", audit.now()))
            answer = (ROOT / f"tests/fixtures/ai_answer_scenario_{letter}.json").read_text(encoding="utf-8")
            replay = httpx.MockTransport(lambda request, body=answer: httpx.Response(
                200, json={"stop_reason": "end_turn", "content": [{"type": "text", "text": body}]}))
            assistant.analyse(conn, alert, llm, config.fx_to_eur, "analyst", True, replay)
            row = conn.execute("SELECT origin, validation_json FROM analyses ORDER BY id DESC LIMIT 1").fetchone()
            if row["origin"] != "llm":
                sys.exit(f"Scenario {letter}: the recorded answer was rejected: {row['validation_json']}")
            action, why = DECISIONS[letter]
            with db.write(conn):
                workflow.decide(conn, ANALYST, alert, action, why, config)
            report = reports.build(conn, alert)
            name = f"scenario_{letter}_{alert}_report"
            (OUT / f"{name}.pdf").write_bytes(reports.to_pdf(report))
            (OUT / f"{name}.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
            print("written:", name)
        conn.close()


if __name__ == "__main__":
    main()
