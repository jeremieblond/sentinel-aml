"""Human decisions on alerts. This is the only code that changes an alert's status.

    Open / Information requested / Monitoring --> any of the four analyst decisions
    Escalated                                 --> compliance officer only
    Pending closure                           --> a second person confirms or returns it
    Closed                                    --> an officer can reopen it

Every call needs an authenticated user and a written rationale. The database refuses
a status change that has no matching decision (see db.py).
"""
from __future__ import annotations

import json
import sqlite3

from . import audit
from .auth import User
from .rules_config import DetectionConfig

OPEN, INFO, MONITORING = "Open", "Information requested", "Monitoring"
ESCALATED, PENDING, CLOSED = "Escalated", "Pending closure", "Closed"
STATUSES = [OPEN, INFO, MONITORING, ESCALATED, PENDING, CLOSED]
MIN_RATIONALE = 15

ACTIONS = {
    "request_information": "Request more information",
    "continue_monitoring": "Continue monitoring",
    "escalate": "Escalate to compliance officer",
    "close": "Close: no further action",
    "confirm_closure": "Confirm closure (second person)",
    "return_to_analyst": "Return to analyst",
    "reopen": "Reopen",
}


class DecisionRefused(ValueError):
    pass


def _last(conn: sqlite3.Connection, alert_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM decisions WHERE alert_id=? ORDER BY id DESC LIMIT 1", (alert_id,)).fetchone()


def _needs_second_person(alert: sqlite3.Row, config: DetectionConfig) -> bool:
    w = config.workflow
    return ((w.second_person_for_high_risk and alert["category"] == "High")
            or (w.second_person_when_insufficient and alert["evidence_status"] == "Insufficient"))


def available(conn: sqlite3.Connection, alert: sqlite3.Row, user: User) -> list[str]:
    if not user.can("decide"):
        return []
    officer = user.can("officer_decide")
    status = alert["status"]
    if status in (OPEN, INFO, MONITORING):
        return ["request_information", "continue_monitoring", "escalate", "close"]
    if not officer:
        return []
    if status == ESCALATED:
        return ["request_information", "close", "return_to_analyst"]
    if status == PENDING:
        last = _last(conn, alert["id"])
        own = last is not None and last["username"] == user.username
        return ["return_to_analyst"] if own else ["confirm_closure", "return_to_analyst"]
    return ["reopen"]


def decide(conn: sqlite3.Connection, user: User, alert_id: str, action: str, rationale: str,
           config: DetectionConfig) -> dict:
    """Record a decision. Call inside db.write()."""
    if not isinstance(user, User):
        raise DecisionRefused("Only an authenticated person can record a decision.")
    alert = conn.execute("SELECT * FROM alerts WHERE id=?", (alert_id,)).fetchone()
    if alert is None:
        raise DecisionRefused("Unknown alert.")
    if action not in ACTIONS:
        raise DecisionRefused("Unknown decision.")
    if action not in available(conn, alert, user):
        raise DecisionRefused(f"'{ACTIONS[action]}' is not available to a {user.role} "
                              f"when the alert is '{alert['status']}'.")
    rationale = rationale.strip()
    if len(rationale) < MIN_RATIONALE:
        raise DecisionRefused(f"Write a rationale of at least {MIN_RATIONALE} characters.")

    status = alert["status"]
    if action == "close":
        last = _last(conn, alert_id)
        # An officer closing a case escalated by someone else already is the second person.
        reviewed_by_two = status == ESCALATED and last is not None and last["username"] != user.username
        target = PENDING if _needs_second_person(alert, config) and not reviewed_by_two else CLOSED
    else:
        target = {"request_information": INFO, "continue_monitoring": MONITORING, "escalate": ESCALATED,
                  "confirm_closure": CLOSED, "return_to_analyst": OPEN, "reopen": OPEN}[action]
    decision_id = conn.execute(
        "INSERT INTO decisions(alert_id,action,from_status,to_status,rationale,username,role,created_at)"
        " VALUES(?,?,?,?,?,?,?,?)",
        (alert_id, action, status, target, rationale, user.username, user.role, audit.now())).lastrowid
    conn.execute("UPDATE alerts SET status=?, last_decision_id=?, updated_at=? WHERE id=?",
                 (target, decision_id, audit.now(), alert_id))
    audit.record(conn, user.username, "human", "decision_recorded", alert_id,
                 {"decision_id": decision_id, "decision": ACTIONS[action], "from": status, "to": target,
                  "rationale": rationale, "role": user.role, "score_at_decision": alert["score"],
                  "evidence_status": alert["evidence_status"],
                  "escalation_was_recommended": bool(json.loads(alert["escalation_reasons_json"]))})
    return {"decision_id": decision_id, "from": status, "to": target}
