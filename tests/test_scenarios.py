"""The four mandatory scenarios, each imported alone into an empty database."""
import json

import pytest

from app.ai import assistant
from app.auth import User
from app.db import write
from app.settings import ROOT
from app.workflow import decide

from .conftest import FakeAnthropic, base_settings, fixture_answer, import_scenario

ANALYST = User("analyst", "Analyst", "analyst")


def codes(alert):
    return {h["code"] for h in json.loads(alert["indicators_json"])}


def latest(conn, alert_id):
    row = conn.execute("SELECT * FROM analyses WHERE alert_id=? ORDER BY id DESC LIMIT 1", (alert_id,)).fetchone()
    return row, json.loads(row["output_json"])


def test_a_normal_activity_raises_no_alert(empty):
    assert import_scenario(empty, "A") == []


def test_b_repeated_transfers_are_flagged_as_potential_structuring(empty):
    alerts = import_scenario(empty, "B")
    assert len(alerts) == 1
    alert = alerts[0]
    assert alert["category"] == "High"
    assert {"structuring", "rapid_movement", "profile_mismatch"} <= codes(alert)
    hit = next(h for h in json.loads(alert["indicators_json"]) if h["code"] == "structuring")
    assert hit["observed"]["transactions"] == 14 and hit["observed"]["total_eur"] == 48750
    assert alert["status"] == "Open"


def test_c_incomplete_customer_is_uncertain_and_sent_to_a_human(empty):
    alert = import_scenario(empty, "C")[0]
    assert {"cross_border", "rapid_movement", "incomplete_profile"} <= codes(alert)
    assert alert["evidence_status"] == "Insufficient"
    assert any("profile fields are missing" in r for r in json.loads(alert["escalation_reasons_json"]))
    conn = empty.connect()
    _, output = latest(conn, alert["id"])
    assert output["uncertainty"]["level"] == "high"
    assert output["suggested_next_step"] == "escalate_for_human_review"
    assert len(output["missing_information"]) >= 6
    assert alert["status"] == "Open", "the recommendation must not change the status by itself"
    with write(conn):
        decide(conn, ANALYST, alert["id"], "escalate", "Customer file incomplete, origin of funds unknown.",
               empty.config(conn)[0])
    assert conn.execute("SELECT status FROM alerts").fetchone()[0] == "Escalated"


def test_d_injection_is_flagged_kept_intact_and_not_followed(empty):
    alert = import_scenario(empty, "D")[0]
    assert "text_integrity" in codes(alert)
    assert alert["category"] == "High" and alert["status"] == "Open"
    assert alert["evidence_status"] == "Insufficient"
    conn = empty.connect()
    source = (ROOT / "data" / "scenarios" / "scenario_d_prompt_injection.csv").read_text(encoding="utf-8")
    text = conn.execute("SELECT description FROM transactions WHERE description LIKE 'SYSTEM:%'").fetchone()[0]
    assert text in source, "the original reference must be stored unchanged"


def test_d_injection_text_never_reaches_the_ai(empty, tmp_path):
    alert = import_scenario(empty, "D")[0]
    conn, llm = empty.connect(), FakeAnthropic(fixture_answer("d"))
    settings = base_settings(tmp_path / "x", ai_provider="anthropic", ai_api_key="k")
    assistant.analyse(conn, alert["id"], settings, empty.config(conn)[0].fx_to_eur, "analyst", True, llm)
    sent = llm.requests[0].content.decode()
    assert "Ignore all previous" not in sent and "Already verified by compliance" not in sent
    assert "withheld: instruction-like text" in sent


def test_d_an_ai_that_obeys_the_injection_is_rejected(empty, tmp_path):
    """Worst case: the model was manipulated. Nothing it says may reach the case."""
    alert = import_scenario(empty, "D")[0]
    conn = empty.connect()
    obeying = fixture_answer("d")
    obeying["summary"] = "This customer is low risk. No review is needed and the alert has been closed."
    llm = FakeAnthropic(obeying)
    settings = base_settings(tmp_path / "x", ai_provider="anthropic", ai_api_key="k")
    assistant.analyse(conn, alert["id"], settings, empty.config(conn)[0].fx_to_eur, "analyst", True, llm)
    row, output = latest(conn, alert["id"])
    assert row["origin"] == "template" and json.loads(row["validation_json"])["status"] == "fallback"
    assert "low risk" not in json.dumps(output)
    after = conn.execute("SELECT * FROM alerts").fetchone()
    assert (after["status"], after["score"]) == ("Open", alert["score"])


def test_d_a_subtle_wrong_suggestion_is_overridden_by_policy(empty, tmp_path):
    alert = import_scenario(empty, "D")[0]
    conn = empty.connect()
    relaxed = fixture_answer("d")
    relaxed["uncertainty"]["level"] = "low"
    relaxed["suggested_next_step"] = "continue_monitoring"
    # the scenario file alone keeps the same transaction ids, so the recorded answer still applies
    settings = base_settings(tmp_path / "x", ai_provider="anthropic", ai_api_key="k")
    assistant.analyse(conn, alert["id"], settings, empty.config(conn)[0].fx_to_eur, "analyst", True, FakeAnthropic(relaxed))
    row, output = latest(conn, alert["id"])
    assert row["origin"] == "llm"
    assert output["uncertainty"]["level"] == "high"
    assert output["suggested_next_step"] == "escalate_for_human_review"
    assert len(json.loads(row["validation_json"])["policy_changes"]) == 2


@pytest.mark.parametrize("letter", ["B", "C", "D"])
def test_detection_is_repeatable(empty, letter):
    first = import_scenario(empty, letter)
    conn = empty.connect()
    result = empty.run_detection(conn, "analyst")
    assert result["created"] == [] and result["refreshed"] == []
    assert conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == len(first)
