"""Runs one analysis: evidence -> provider -> validation -> policy -> storage.

This module never imports the workflow. It can store an analysis, and nothing else.
"""
from __future__ import annotations

import json
import sqlite3

from .. import audit
from ..db import write
from ..settings import Settings
from . import evidence, prompts, template
from .providers import PROVIDERS, ProviderError
from .validator import InvalidAnalysis, parse, validate


def _apply_policy(output: dict, pack: dict) -> list[str]:
    """Fixed rules that override the AI when the evidence is insufficient."""
    changes = []
    if pack["case"]["evidence_status"] == "Insufficient":
        if output["uncertainty"]["level"] != "high":
            output["uncertainty"]["level"] = "high"
            changes.append("Uncertainty raised to high because the evidence is insufficient.")
        if output["suggested_next_step"] != "escalate_for_human_review":
            output["suggested_next_step"] = "escalate_for_human_review"
            changes.append("Next step set to human escalation because the evidence is insufficient.")
    return changes


def generate(pack: dict, codes: list[str], settings: Settings, use_llm: bool, transport=None) -> dict:
    """Return the validated output and how it was obtained. Never raises for an AI failure."""
    rejected: list[dict] = []
    failure = None
    if use_llm:
        failure = settings.ai_problem()
        problems: list[str] | None = None
        for attempt in (1, 2):
            if failure:
                break
            try:
                text = PROVIDERS[settings.ai_provider](
                    prompts.SYSTEM, prompts.user_message(pack, problems), settings, transport)
                output = validate(parse(text), pack).model_dump()
                return {"origin": "llm", "provider": settings.ai_provider, "model": settings.ai_model,
                        "output": output, "validation": {
                            "status": "passed", "attempts": attempt, "rejected_attempts": rejected,
                            "policy_changes": _apply_policy(output, pack)}}
            except InvalidAnalysis as exc:
                problems = exc.problems
                rejected.append({"attempt": attempt, "problems": problems})
            except ProviderError as exc:
                failure = str(exc)
        failure = failure or "The AI answer failed the automatic checks twice and was discarded."
    output = validate(template.write(pack, codes), pack).model_dump()
    return {"origin": "template", "provider": "template", "model": "none", "output": output,
            "validation": {"status": "fallback" if use_llm else "passed", "attempts": len(rejected),
                           "rejected_attempts": rejected, "failure": failure,
                           "policy_changes": _apply_policy(output, pack)}}


def analyse(conn: sqlite3.Connection, alert_id: str, settings: Settings, fx: dict[str, float],
            requested_by: str, use_llm: bool, transport=None) -> int:
    alert = conn.execute("SELECT * FROM alerts WHERE id=?", (alert_id,)).fetchone()
    pack = evidence.build(conn, alert, fx)
    codes = [h["code"] for h in json.loads(alert["indicators_json"])]
    result = generate(pack, codes, settings, use_llm, transport)   # slow part: no lock held
    with write(conn):
        analysis_id = conn.execute(
            "INSERT INTO analyses(alert_id,origin,provider,model,requested_by,evidence_sha256,evidence_json,"
            "output_json,validation_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (alert_id, result["origin"], result["provider"], result["model"], requested_by,
             evidence.digest(pack), json.dumps(pack, ensure_ascii=False, default=float),
             json.dumps(result["output"], ensure_ascii=False), json.dumps(result["validation"]),
             audit.now())).lastrowid
        llm = result["origin"] == "llm"
        audit.record(conn, f"{result['provider']}:{result['model']}" if llm else "template",
                     "ai" if llm else "system", "analysis_stored", alert_id,
                     {"analysis_id": analysis_id, "requested_by": requested_by,
                      "validation": result["validation"]["status"],
                      "rejected_attempts": len(result["validation"]["rejected_attempts"])})
    return analysis_id


def brief_all(conn: sqlite3.Connection, alert_ids: list[str], settings: Settings, fx: dict[str, float],
              requested_by: str, use_llm: bool = False) -> None:
    for alert_id in alert_ids:
        analyse(conn, alert_id, settings, fx, requested_by, use_llm)
