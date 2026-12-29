"""Runs the indicators, groups them into alerts and stores the result.

Detection is repeatable: running it again on the same data creates nothing new, and
it never changes the status of an existing alert.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3

import pandas as pd

from .. import audit, guard, scoring
from ..rules_config import DetectionConfig
from . import rules, statistical
from .base import CONTEXT, Hit, load_transactions, make_hit

PROFILE_FIELDS = {
    "activity": "Occupation or business activity",
    "source_of_funds": "Source of funds",
    "expected_monthly_volume_eur": "Expected monthly volume",
    "expected_countries": "Expected countries of activity",
    "country": "Country of residence or registration",
    "kyc_last_review": "Date of the last customer due diligence review",
}


def text_integrity(tx: pd.DataFrame) -> list[Hit]:
    hits = []
    for i, description in enumerate(tx["description"]):
        reasons = guard.scan(description)
        if reasons:
            row = tx.iloc[[i]]
            hits.append(make_hit(
                "text_integrity", CONTEXT, "Instruction-like or misleading payment reference",
                f"The payment reference of {row['transaction_id'].iloc[0]} {'; '.join(reasons)}. "
                "It is kept as evidence and is not followed.",
                {"transactions": 1, "reasons": reasons}, {}, 1.0, row))
    return hits


def group(hits: list[Hit], gap_days: int) -> list[list[Hit]]:
    """Indicators close in time describe the same behaviour and form one alert."""
    gap = pd.Timedelta(days=gap_days)
    clusters: list[list[Hit]] = []
    end = None
    for hit in sorted(hits, key=lambda h: (h.start, h.end, h.code)):
        start, stop = pd.Timestamp(hit.start), pd.Timestamp(hit.end)
        if clusters and start <= end + gap:
            clusters[-1].append(hit)
            end = max(end, stop)
        else:
            clusters.append([hit])
            end = stop
    return clusters


def missing_information(profile: dict, tx: pd.DataFrame) -> tuple[list[dict], int]:
    items, missing_fields = [], 0
    if not profile["has_profile"]:
        items.append({"field": "profile", "item": "No customer profile on file",
                      "why": "Activity cannot be compared with what is expected from this customer."})
    for column, label in PROFILE_FIELDS.items():
        if profile[column] in (None, ""):
            missing_fields += 1
            items.append({"field": column, "item": label, "why": "Not recorded in the customer profile."})
    unknown = int((tx["direction"] == "unknown").sum())
    if unknown:
        items.append({"field": "direction", "item": "Direction of some transactions",
                      "why": f"For {unknown} transaction(s), neither account is known to belong to the customer."})
    elif tx["account_inferred"].any():
        items.append({"field": "account", "item": "Confirmation of the customer's account number",
                      "why": "The account was inferred from the transactions, not taken from a profile."})
    blank = int((tx["description"].str.strip() == "").sum())
    if blank:
        items.append({"field": "description", "item": "Purpose of payment",
                      "why": f"{blank} transaction(s) in this alert have no payment reference."})
    return items, missing_fields


def assess_evidence(profile: dict, hits: list[Hit], tx: pd.DataFrame,
                    config: DetectionConfig) -> tuple[str, list[dict], list[str]]:
    """Deterministic policy: is there enough on file to decide, or must a human take it up?"""
    missing, missing_fields = missing_information(profile, tx)
    reasons = []
    if not profile["has_profile"]:
        reasons.append("There is no customer profile on file.")
    elif missing_fields >= config.evidence.insufficient_missing_fields:
        reasons.append(f"{missing_fields} key profile fields are missing.")
    if (tx["direction"] == "unknown").any():
        reasons.append("The direction of some transactions cannot be determined.")
    if any(h.code == "text_integrity" for h in hits):
        reasons.append("A payment reference contains instruction-like or misleading text, "
                       "so the stated purpose cannot be relied on.")
    status = "Insufficient" if reasons else ("Partial" if missing else "Sufficient for review")
    return status, missing, reasons


def build_alerts(conn: sqlite3.Connection, config: DetectionConfig) -> list[dict]:
    frame = load_transactions(conn, config.fx_to_eur)
    if frame.empty:
        return []
    profiles = {r["customer_id"]: dict(r) for r in conn.execute("SELECT * FROM customers")}
    peers = {}
    if config.statistics.peer_group_outlier.enabled:
        peers = statistical.peer_group_outliers(
            frame, {k: v["segment"] for k, v in profiles.items()}, config.statistics.peer_group_outlier)
    drafts = []
    for customer, tx in frame.groupby("customer_id"):
        tx = tx.reset_index(drop=True)
        profile = profiles[customer]
        hits = (rules.run(tx, profile, config.rules) + statistical.run(tx, config.statistics)
                + peers.get(customer, []) + text_integrity(tx))
        for cluster in group(hits, config.alerting.merge_gap_days):
            ids = {t for h in cluster for t in h.txn_ids}
            rows = tx[tx["transaction_id"].isin(ids)]
            status, missing, reasons = assess_evidence(profile, cluster, rows, config)
            fields = [m["item"] for m in missing if m["field"] in PROFILE_FIELDS or m["field"] == "profile"]
            if fields:
                cluster = cluster + [make_hit(
                    "incomplete_profile", CONTEXT, "Incomplete customer information",
                    f"{len(fields)} item(s) missing: {'; '.join(fields)}.",
                    {"missing_items": len(fields)}, {},
                    1.0 if status == "Insufficient" else 0.5, rows)]
            result = scoring.score(cluster, config)
            main = [c for c in result["contributions"] if c["kind"] != CONTEXT] or result["contributions"]
            drafts.append({
                "customer_id": customer, "pattern": max(main, key=lambda c: c["points"])["name"],
                "score": result, "hits": [h.as_dict() for h in cluster], "txn_ids": rows["transaction_id"].tolist(),
                "amount_eur": round(float(rows["amount_eur"].sum()), 2),
                "start": rows["booked_at"].min(), "end": rows["booked_at"].max(),
                "evidence_status": status, "missing": missing, "reasons": reasons})
    return drafts


def _fingerprint(draft: dict) -> str:
    return hashlib.sha256(json.dumps(
        [draft["customer_id"], draft["txn_ids"], draft["hits"], draft["score"],
         draft["missing"], draft["reasons"]], sort_keys=True, default=float).encode()).hexdigest()


def detect(conn: sqlite3.Connection, config: DetectionConfig, config_version: int, actor: str) -> dict:
    """Create or refresh alerts. Call inside db.write()."""
    drafts = build_alerts(conn, config)
    existing: dict[str, list[dict]] = {}
    for row in conn.execute("SELECT id, customer_id, status, fingerprint, txn_ids_json FROM alerts"):
        existing.setdefault(row["customer_id"], []).append(
            {**dict(row), "txns": set(json.loads(row["txn_ids_json"]))})
    number = conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0]
    created, refreshed, unchanged = [], [], 0
    used: set[str] = set()
    drafts.sort(key=lambda d: (d["end"], d["customer_id"]))
    for draft in drafts:
        ids, mark, now = set(draft["txn_ids"]), _fingerprint(draft), audit.now()
        overlapping = [a for a in existing.get(draft["customer_id"], []) if a["txns"] & ids]
        if any(a["fingerprint"] == mark for a in overlapping):
            unchanged += 1
            continue
        still_open = [a for a in overlapping if a["status"] != "Closed" and a["id"] not in used]
        closed = [a for a in overlapping if a["status"] == "Closed"]
        if not still_open and any(ids <= a["txns"] for a in closed):
            unchanged += 1      # already reviewed and closed by a human: not raised again
            continue
        values = (draft["pattern"], draft["score"]["value"], draft["score"]["category"],
                  json.dumps(draft["score"]), json.dumps(draft["hits"], default=float),
                  json.dumps(draft["txn_ids"]), draft["amount_eur"], draft["start"], draft["end"],
                  draft["evidence_status"], json.dumps(draft["missing"]), json.dumps(draft["reasons"]),
                  mark, config_version, now)
        if still_open:
            alert_id = still_open[0]["id"]
            used.add(alert_id)
            conn.execute(
                "UPDATE alerts SET pattern=?,score=?,category=?,score_json=?,indicators_json=?,txn_ids_json=?,"
                "amount_eur=?,window_start=?,window_end=?,evidence_status=?,missing_json=?,"
                "escalation_reasons_json=?,fingerprint=?,config_version=?,updated_at=? WHERE id=?",
                (*values, alert_id))
            refreshed.append(alert_id)
            audit.record(conn, "detection-engine", "system", "alert_refreshed", alert_id,
                         {"score": draft["score"]["value"], "transactions": len(ids)})
        else:
            number += 1
            alert_id = f"AML-{number:04d}"
            conn.execute(
                "INSERT INTO alerts(pattern,score,category,score_json,indicators_json,txn_ids_json,amount_eur,"
                "window_start,window_end,evidence_status,missing_json,escalation_reasons_json,fingerprint,"
                "config_version,updated_at,id,customer_id,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (*values, alert_id, draft["customer_id"], now))
            created.append(alert_id)
            audit.record(conn, "detection-engine", "system", "alert_created", alert_id,
                         {"score": draft["score"]["value"], "category": draft["score"]["category"],
                          "indicators": sorted({h["code"] for h in draft["hits"]}),
                          "evidence": draft["evidence_status"]})
    result = {"created": created, "refreshed": refreshed, "unchanged": unchanged}
    audit.record(conn, actor, "human" if actor != "system" else "system", "detection_run", "transactions",
                 {"created": len(created), "refreshed": len(refreshed), "unchanged": unchanged,
                  "config_version": config_version})
    return result
