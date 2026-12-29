"""Each rule on both sides of its threshold, plus statistics and scoring."""
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from app import scoring
from app.detection import rules, statistical
from app.detection.base import Hit
from app.rules_config import DetectionConfig, load_default
from app.settings import ROOT

CONFIG = load_default(ROOT / "config" / "detection.yaml")
T0 = datetime(2026, 6, 1, 9)


def tx(items):
    """items: (hours after T0, amount, direction, counterparty, country)"""
    frame = pd.DataFrame([{"transaction_id": f"T{n}", "when": pd.Timestamp(T0 + timedelta(hours=h)), "amount_eur": float(a),
                           "direction": d, "counterparty": c, "counter_country": x,
                           "origin_country": "FR" if d == "out" else x, "destination_country": x if d == "out" else "FR"}
                          for n, (h, a, d, c, x) in enumerate(items)])
    return frame.sort_values("when", ignore_index=True)


def found(name, items, profile=None):
    return getattr(rules, name)(tx(items), profile or {}, getattr(CONFIG.rules, name))


def test_structuring_just_below_threshold():
    assert found("structuring", [(0, 9500, "in", "a", "FR"), (5, 9100, "in", "a", "FR"), (30, 8800, "in", "a", "FR")])
    assert not found("structuring", [(0, 9500, "in", "a", "FR"), (5, 9100, "in", "a", "FR")])
    assert not found("structuring", [(0, 9500, "in", "a", "FR"), (30, 9100, "in", "a", "FR"), (49, 8800, "in", "a", "FR")])
    assert not found("structuring", [(h, 10000, "in", "a", "FR") for h in (0, 5, 9)]), "at the threshold is not below it"


def test_smurfing_needs_several_counterparties_and_similar_amounts():
    many = [(h, 3000 + 20 * h, "in", f"p{h}", "FR") for h in range(8)]
    assert found("structuring", many)
    assert not found("structuring", [(h, a, d, "same", x) for h, a, d, _, x in many])
    assert not found("structuring", many[:7])
    mixed = [(h, a * (1 if h % 2 else 0.2), d, c, x) for h, a, d, c, x in many]
    assert not found("structuring", mixed)


def test_rapid_movement():
    assert found("rapid_movement", [(0, 20000, "in", "a", "FR"), (20, 16000, "out", "b", "FR")])
    assert not found("rapid_movement", [(0, 20000, "in", "a", "FR"), (20, 15900, "out", "b", "FR")])
    assert not found("rapid_movement", [(0, 20000, "in", "a", "FR"), (49, 19000, "out", "b", "FR")])
    assert not found("rapid_movement", [(0, 19000, "out", "b", "FR"), (5, 20000, "in", "a", "FR")]), "order matters"


def test_cross_border_ignores_declared_and_established_countries():
    payment = [(0, 9000, "out", "a", "SG")]
    assert found("cross_border", payment, {"expected_countries": "FR;DE"})
    assert not found("cross_border", payment, {"expected_countries": "FR;SG"})
    assert not found("cross_border", [(0, 4999, "out", "a", "SG")])
    old = [(0, 100, "out", "a", "SG"), (24 * 60, 9000, "out", "a", "SG")]
    assert not found("cross_border", old), "a country used for two months is no longer new"


def test_dormant_reactivation():
    assert found("dormant_reactivation", [(0, 50, "in", "a", "FR"), (24 * 180, 12000, "in", "a", "FR")])
    assert not found("dormant_reactivation", [(0, 50, "in", "a", "FR"), (24 * 179, 12000, "in", "a", "FR")])
    assert not found("dormant_reactivation", [(0, 50, "in", "a", "FR"), (24 * 200, 900, "in", "a", "FR")])


def test_frequency_needs_history():
    history = [(24 * 7 * w, 50, "out", "a", "FR") for w in range(8)]
    burst = [(24 * 60 + h, 50, "out", "a", "FR") for h in range(12)]
    assert found("frequency", history + burst)
    assert not found("frequency", history + burst[:11])
    assert not found("frequency", burst)


def test_profile_mismatch():
    flows = [(0, 9000, "in", "a", "FR"), (24, 9000, "in", "a", "FR")]
    assert found("profile_mismatch", flows, {"expected_monthly_volume_eur": 9000})
    assert not found("profile_mismatch", flows, {"expected_monthly_volume_eur": 9001})
    assert not found("profile_mismatch", flows, {}), "no declared volume: reported as missing, not guessed"


def test_new_beneficiaries():
    start = [(0, 10, "out", "old", "FR")]
    new = [(24 * 40 + h, 2000, "out", f"n{h}", "FR") for h in range(3)]
    assert found("new_beneficiaries", start + new)
    assert not found("new_beneficiaries", start + new[:2])
    assert not found("new_beneficiaries", new), "a new account has only new beneficiaries"


def test_statistical_outlier_uses_only_earlier_transactions():
    usual = [(24 * d, 1000 + 10 * (d % 5), "out", "a", "FR") for d in range(20)]
    c = CONFIG.statistics.amount_outlier
    hits = statistical.amount_outlier(tx(usual + [(24 * 21, 30000, "out", "a", "FR")]), c)
    assert len(hits) == 1 and hits[0].kind == "statistical_indicator"
    assert not statistical.amount_outlier(tx(usual + [(24 * 21, 1200, "out", "a", "FR")]), c)
    assert not statistical.amount_outlier(tx([(0, 30000, "out", "a", "FR")] + [(h + 24, a, d, x, y) for h, a, d, x, y in usual]), c)


def test_robust_z_is_finite_when_all_values_are_equal():
    z, median = statistical.robust_z(1000, np.full(20, 1000.0))
    assert z == 0 and median == pytest.approx(1000)


def hit(code, kind, severity):
    return Hit(code, kind, code, "f", {}, {}, severity, ["T"], "2026-01-01", "2026-01-01")


def test_score_is_the_sum_of_its_lines_and_never_above_100():
    result = scoring.score([hit("structuring", "deterministic_rule", 1), hit("rapid_movement", "deterministic_rule", 0.6)], CONFIG)
    assert result["value"] == 55 == sum(c["points"] for c in result["contributions"])
    everything = [hit(n, "deterministic_rule", 1) for n in type(CONFIG.rules).model_fields]
    assert scoring.score(everything, CONFIG)["value"] == 100


def test_repeated_indicator_counts_once_and_statistics_are_capped():
    twice = [hit("structuring", "deterministic_rule", 0.6), hit("structuring", "deterministic_rule", 1)]
    assert scoring.score(twice, CONFIG)["value"] == 40
    stats = [hit(n, "statistical_indicator", 1) for n in ("amount_outlier", "weekly_volume_outlier", "peer_group_outlier")]
    assert scoring.score(stats, CONFIG)["value"] <= CONFIG.statistics.max_total_points


def test_score_is_never_called_a_probability():
    assert "not a probability" in scoring.score([hit("frequency", "deterministic_rule", 1)], CONFIG)["note"]


def test_configuration_refuses_unknown_keys_and_bad_ranges():
    data = CONFIG.model_dump()
    data["rules"]["structuring"]["points"] = -5
    with pytest.raises(ValueError):
        DetectionConfig.model_validate(data)
    data = CONFIG.model_dump()
    data["rules"]["strcturing"] = {}
    with pytest.raises(ValueError):
        DetectionConfig.model_validate(data)


def test_demo_dataset_gives_the_expected_queue(conn):
    rows = {r["customer_id"]: r for r in conn.execute("SELECT * FROM alerts")}
    assert set(rows) == {"C-1002", "C-1003", "C-1004", "C-1005", "C-1006", "C-1007", "C-3005", "C-4009"}
    assert rows["C-1006"]["pattern"] == "Dormant account reactivation"
    assert {r["category"] for r in rows.values()} == {"High", "Medium", "Low"}
    assert rows["C-4009"]["category"] == "Low", "a busy sale week is unusual, not high risk"
