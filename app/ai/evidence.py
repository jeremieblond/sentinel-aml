"""Builds the evidence file: the only thing an AI provider ever receives.

 * Data minimisation: no customer name, masked account numbers.
 * Every fact has an identifier the AI must cite.
 * Third-party text is labelled untrusted. Text that looks like an instruction is
   withheld from the AI; the analyst still sees the original on screen.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3

from .. import guard
from ..detection.base import load_transactions
from ..detection.engine import PROFILE_FIELDS
from ..scoring import NOTE

MAX_TRANSACTIONS = 40
MAX_DOCUMENT_CHARS = 3000
WITHHELD = "[withheld: instruction-like text, original visible to the analyst]"
_LONG_NUMBER = re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9 ]{10,30}\b|\b\d(?:[ -]?\d){9,}\b")


def mask_account(account: str) -> str:
    return f"{account[:2]}...{account[-4:]}" if len(account) > 6 else "..."


def safe_text(text: str | None) -> str | None:
    if not text or not text.strip():
        return None
    return WITHHELD if guard.scan(text) else _LONG_NUMBER.sub("[number masked]", guard.normalise(text))


def build(conn: sqlite3.Connection, alert: sqlite3.Row, fx: dict[str, float]) -> dict:
    profile = dict(conn.execute("SELECT * FROM customers WHERE customer_id=?", (alert["customer_id"],)).fetchone())
    hits, score = json.loads(alert["indicators_json"]), json.loads(alert["score_json"])
    ids = json.loads(alert["txn_ids_json"])
    frame = load_transactions(conn, fx, alert["customer_id"])
    rows = frame[frame["transaction_id"].isin(ids)]
    # Always keep transactions with flagged text, then the largest ones.
    flagged = [t for h in hits if h["code"] == "text_integrity" for t in h["txn_ids"]]
    order = rows.assign(first=~rows["transaction_id"].isin(flagged)).sort_values(
        ["first", "amount_eur"], ascending=[True, False])
    shown = rows[rows["transaction_id"].isin(order["transaction_id"].head(MAX_TRANSACTIONS))]
    shown_ids = set(shown["transaction_id"])

    documents = []
    for n, doc in enumerate(conn.execute("SELECT * FROM documents WHERE alert_id=? ORDER BY id", (alert["id"],)), 1):
        documents.append({"id": f"DOC-{n}", "pages": doc["pages"],
                          "untrusted_text": safe_text(doc["text"][:MAX_DOCUMENT_CHARS])})
    missing = [{"id": f"MISSING-{n}", "item": m["item"], "why": m["why"]}
               for n, m in enumerate(json.loads(alert["missing_json"]), 1)]
    if not documents:
        missing.append({"id": f"MISSING-{len(missing) + 1}", "item": "Supporting documents",
                        "why": "No invoice, contract or other document is attached to this alert."})
    return {
        "case": {"id": "CASE", "alert_id": alert["id"], "customer_reference": alert["customer_id"],
                 "customer_type": profile["customer_type"], "segment": profile["segment"],
                 "period_start": alert["window_start"][:10], "period_end": alert["window_end"][:10],
                 "transactions_in_alert": len(rows), "transactions_listed_below": len(shown),
                 "total_eur": alert["amount_eur"],
                 "total_in_eur": round(float(rows.loc[rows["direction"] == "in", "amount_eur"].sum()), 2),
                 "total_out_eur": round(float(rows.loc[rows["direction"] == "out", "amount_eur"].sum()), 2),
                 "evidence_status": alert["evidence_status"],
                 "evidence_status_reasons": json.loads(alert["escalation_reasons_json"])},
        "history": {"id": "HISTORY", "transactions_on_file": len(frame),
                    "first_transaction": frame["booked_at"].min()[:10],
                    "last_transaction": frame["booked_at"].max()[:10]},
        "risk_score": {"id": "SCORE", "value": score["value"], "category": score["category"], "note": NOTE},
        "indicators": [{"id": f"IND-{n}", "basis": h["kind"], "name": h["name"], "finding": h["finding"],
                        "observed": h["observed"], "configured_threshold": h["threshold"],
                        "period_start": h["start"][:10], "period_end": h["end"][:10],
                        "transaction_ids": [t for t in h["txn_ids"] if t in shown_ids]}
                       for n, h in enumerate(hits, 1)],
        "profile": [{"id": f"PROFILE-{n}", "field": label,
                     "value": safe_text(str(profile[c])) if profile[c] not in (None, "") else None}
                    for n, (c, label) in enumerate(PROFILE_FIELDS.items(), 1)],
        "transactions": [{"id": r.transaction_id, "date_time": r.booked_at, "direction": r.direction,
                          "amount": r.amount, "currency": r.currency, "amount_eur": r.amount_eur,
                          "counterparty": mask_account(r.counterparty), "origin": r.origin_country,
                          "destination": r.destination_country, "type": r.transaction_type,
                          "untrusted_payment_reference": safe_text(r.description)}
                         for r in shown.itertuples(index=False)],
        "documents": documents,
        "missing_information": missing,
    }


def digest(pack: dict) -> str:
    return hashlib.sha256(json.dumps(pack, sort_keys=True, ensure_ascii=False, default=float).encode()).hexdigest()


def reference_ids(pack: dict) -> set[str]:
    ids = {pack["case"]["id"], pack["history"]["id"], pack["risk_score"]["id"]}
    for section in ("indicators", "profile", "transactions", "documents", "missing_information"):
        ids |= {item["id"] for item in pack[section]}
    return ids
