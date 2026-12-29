"""Deterministic AML rules. The same data and configuration always give the same hits.

Each rule receives one customer's transactions sorted by time, the customer profile
and its own configuration block, and returns the episodes that match.
"""
from __future__ import annotations

import pandas as pd

from ..rules_config import Rules
from .base import RULE, Hit, eur, make_hit, severity, windows


def structuring(tx: pd.DataFrame, profile: dict, c) -> list[Hit]:
    hits = []
    span = pd.Timedelta(hours=c.window_hours)
    limit = c.review_threshold_eur
    words = {"in": "incoming", "out": "outgoing"}
    for direction in ("in", "out"):
        side = tx[tx["direction"] == direction]

        near = side[(side["amount_eur"] >= limit * c.near_threshold_ratio) & (side["amount_eur"] < limit)]
        for ep in windows(near, span, lambda w: len(w) >= c.near_threshold_min_count):
            hits.append(make_hit(
                "structuring", RULE, "Potential structuring",
                f"{len(ep)} {words[direction]} transactions just below the illustrative review threshold "
                f"of {eur(limit)}, for a total of {eur(ep['amount_eur'].sum())}.",
                {"transactions": len(ep), "total_eur": round(ep["amount_eur"].sum(), 2),
                 "smallest_eur": ep["amount_eur"].min(), "largest_eur": ep["amount_eur"].max()},
                {"window_hours": c.window_hours, "review_threshold_eur": limit,
                 "from_eur": round(limit * c.near_threshold_ratio, 2),
                 "min_transactions": c.near_threshold_min_count},
                severity(len(ep), c.near_threshold_min_count, c.near_threshold_min_count * 2), ep))

        small = side[side["amount_eur"] < limit * c.near_threshold_ratio]

        def similar(w: pd.DataFrame) -> pd.DataFrame:
            middle = w["amount_eur"].median()
            return w[(w["amount_eur"] / middle - 1).abs() <= c.smurfing_max_variation]

        def fragmented(w: pd.DataFrame) -> bool:
            if len(w) < c.smurfing_min_count:
                return False
            s = similar(w)
            return (len(s) >= c.smurfing_min_count and s["amount_eur"].sum() >= limit
                    and s["counterparty"].nunique() >= c.smurfing_min_counterparties)

        for ep in windows(small, span, fragmented, merge=False):
            ep = similar(ep)
            hits.append(make_hit(
                "structuring", RULE, "Potential smurfing",
                f"{len(ep)} {words[direction]} transactions of similar size with "
                f"{ep['counterparty'].nunique()} different counterparties, for a total of "
                f"{eur(ep['amount_eur'].sum())}. Each one is below the illustrative review threshold.",
                {"transactions": len(ep), "counterparties": int(ep["counterparty"].nunique()),
                 "total_eur": round(ep["amount_eur"].sum(), 2),
                 "smallest_eur": ep["amount_eur"].min(), "largest_eur": ep["amount_eur"].max()},
                {"window_hours": c.window_hours, "review_threshold_eur": limit,
                 "min_transactions": c.smurfing_min_count,
                 "min_counterparties": c.smurfing_min_counterparties},
                severity(len(ep), c.smurfing_min_count, c.smurfing_min_count * 2), ep))
    return hits


def rapid_movement(tx: pd.DataFrame, profile: dict, c) -> list[Hit]:
    moves = tx[tx["direction"].isin(["in", "out"])]

    def split(w: pd.DataFrame) -> tuple[float, float]:
        """Money in, and money out booked at or after the first receipt."""
        amounts, into = w["amount_eur"].to_numpy(), w["direction"].to_numpy() == "in"
        if not into.any():
            return 0.0, 0.0
        times = w["when"].to_numpy()
        after_first = times >= times[into].min()
        return float(amounts[into].sum()), float(amounts[~into & after_first].sum())

    def passes(w: pd.DataFrame) -> bool:
        inflow, outflow = split(w)
        return inflow >= c.min_inflow_eur and outflow >= c.outflow_ratio * inflow

    hits = []
    for ep in windows(moves, pd.Timedelta(hours=c.window_hours), passes, merge=False):
        inflow, outflow = split(ep)
        share = min(outflow / inflow, 1.0)
        first_in = ep.loc[ep["direction"] == "in", "when"].min()
        ep = ep[(ep["direction"] == "in") | (ep["when"] >= first_in)]
        hits.append(make_hit(
            "rapid_movement", RULE, "Rapid movement of funds",
            f"{eur(inflow)} received and {eur(outflow)} sent on shortly afterwards "
            f"({share:.0%} of the inflow).",
            {"inflow_eur": round(inflow, 2), "outflow_eur": round(outflow, 2),
             "share_sent_on_percent": round(share * 100)},
            {"window_hours": c.window_hours, "min_inflow_eur": c.min_inflow_eur,
             "min_share_percent": round(c.outflow_ratio * 100)},
            severity(inflow, c.min_inflow_eur, c.min_inflow_eur * 4), ep))
    return hits


def cross_border(tx: pd.DataFrame, profile: dict, c) -> list[Hit]:
    abroad = tx[(tx["origin_country"] != tx["destination_country"]) & (tx["direction"] != "internal")]
    if abroad.empty:
        return []
    declared = {x for x in (profile.get("expected_countries") or "").split(";") if x}
    first_seen = abroad.groupby("counter_country")["when"].transform("min")
    recent = abroad["when"] - first_seen <= pd.Timedelta(days=c.lookback_days)
    odd = abroad[(abroad["amount_eur"] >= c.min_amount_eur) & recent
                 & ~abroad["counter_country"].isin(declared)]
    hits = []
    for ep in windows(odd, pd.Timedelta(days=c.lookback_days), lambda w: True):
        countries = sorted(ep["counter_country"].unique())
        basis = ("not among the countries declared in the profile" if declared
                 else "new for this customer; the profile declares no expected countries")
        hits.append(make_hit(
            "cross_border", RULE, "Unusual cross-border activity",
            f"{len(ep)} cross-border transaction(s) with {', '.join(countries)} for a total of "
            f"{eur(ep['amount_eur'].sum())}: {basis}.",
            {"transactions": len(ep), "countries": countries, "total_eur": round(ep["amount_eur"].sum(), 2),
             "declared_countries": sorted(declared)},
            {"min_amount_eur": c.min_amount_eur, "new_country_days": c.lookback_days},
            max(severity(len(countries), 1, 3),
                severity(ep["amount_eur"].sum(), c.min_amount_eur, c.min_amount_eur * 6)), ep))
    return hits


def dormant_reactivation(tx: pd.DataFrame, profile: dict, c) -> list[Hit]:
    gaps = tx["when"].diff()
    hits = []
    for position in range(1, len(tx)):
        gap = gaps.iloc[position]
        if gap < pd.Timedelta(days=c.inactivity_days):
            continue
        start = tx["when"].iloc[position]
        after = tx[(tx["when"] >= start) & (tx["when"] <= start + pd.Timedelta(days=c.activity_window_days))]
        total = after["amount_eur"].sum()
        if total >= c.min_amount_eur:
            hits.append(make_hit(
                "dormant_reactivation", RULE, "Dormant account reactivation",
                f"No transaction for {gap.days} days, then {len(after)} transaction(s) for "
                f"{eur(total)} within {c.activity_window_days} days.",
                {"inactive_days": gap.days, "transactions": len(after), "total_eur": round(total, 2)},
                {"min_inactive_days": c.inactivity_days, "activity_window_days": c.activity_window_days,
                 "min_amount_eur": c.min_amount_eur},
                severity(total, c.min_amount_eur, c.min_amount_eur * 5), after))
    return hits


def frequency(tx: pd.DataFrame, profile: dict, c) -> list[Hit]:
    first = tx["when"].iloc[0]

    def baseline(w: pd.DataFrame) -> float | None:
        """Average count per window before this one; needs four windows of history."""
        elapsed = (w["when"].iloc[0] - first) / pd.Timedelta(days=c.window_days)
        return None if elapsed < 4 else float((tx["when"] < w["when"].iloc[0]).sum() / elapsed)

    def passes(w: pd.DataFrame) -> bool:
        if len(w) < c.min_count:
            return False
        usual = baseline(w)
        return usual is not None and len(w) >= c.baseline_multiple * usual

    hits = []
    for ep in windows(tx, pd.Timedelta(days=c.window_days), passes, merge=False):
        usual = baseline(ep) or 0.0
        hits.append(make_hit(
            "frequency", RULE, "Unusual transaction frequency",
            f"{len(ep)} transactions in the period, against a usual {usual:.1f} per {c.window_days} days.",
            {"transactions": len(ep), "usual_count": round(usual, 1)},
            {"window_days": c.window_days, "min_transactions": c.min_count,
             "min_multiple_of_usual": c.baseline_multiple},
            severity(len(ep), c.min_count, c.min_count * 2), ep))
    return hits


def profile_mismatch(tx: pd.DataFrame, profile: dict, c) -> list[Hit]:
    declared = profile.get("expected_monthly_volume_eur")
    if not declared:
        return []  # cannot be evaluated: reported as missing information instead
    limit = declared * c.volume_multiple * c.window_days / 30

    def volume(w: pd.DataFrame) -> float:
        sums = w.groupby("direction")["amount_eur"].sum()
        return float(max(sums.get("in", 0.0), sums.get("out", 0.0)))

    hits = []
    for ep in windows(tx, pd.Timedelta(days=c.window_days), lambda w: volume(w) >= limit):
        # merged episodes can be longer than the window: report the busiest window
        times = ep["when"]
        observed = max(volume(ep[(times >= t) & (times <= t + pd.Timedelta(days=c.window_days))]) for t in times)
        multiple = observed / (declared * c.window_days / 30)
        big = ep[ep["amount_eur"] >= ep["amount_eur"].quantile(0.5)]
        hits.append(make_hit(
            "profile_mismatch", RULE, "Activity inconsistent with the customer profile",
            f"Up to {eur(observed)} moved in {c.window_days} days, against a declared "
            f"monthly volume of {eur(declared)} ({multiple:.1f} times).",
            {"volume_eur": round(observed, 2), "declared_monthly_eur": declared,
             "multiple_of_declared": round(multiple, 1)},
            {"window_days": c.window_days, "min_multiple": c.volume_multiple},
            severity(multiple, c.volume_multiple, c.volume_multiple * 3), big))
    return hits


def new_beneficiaries(tx: pd.DataFrame, profile: dict, c) -> list[Hit]:
    outs = tx[tx["direction"] == "out"]
    first = outs[~outs["counterparty"].duplicated()]
    first = first[first["when"] >= tx["when"].iloc[0] + pd.Timedelta(days=c.min_history_days)]
    hits = []
    for ep in windows(first, pd.Timedelta(days=c.window_days),
                      lambda w: len(w) >= c.min_new_beneficiaries and w["amount_eur"].sum() >= c.min_total_eur):
        hits.append(make_hit(
            "new_beneficiaries", RULE, "Multiple transfers to new beneficiaries",
            f"{len(ep)} beneficiaries paid for the first time, for a total of {eur(ep['amount_eur'].sum())}.",
            {"new_beneficiaries": len(ep), "total_eur": round(ep["amount_eur"].sum(), 2)},
            {"window_days": c.window_days, "min_new_beneficiaries": c.min_new_beneficiaries,
             "min_total_eur": c.min_total_eur},
            severity(len(ep), c.min_new_beneficiaries, c.min_new_beneficiaries * 2), ep))
    return hits


def run(tx: pd.DataFrame, profile: dict, config: Rules) -> list[Hit]:
    hits: list[Hit] = []
    for rule in (structuring, rapid_movement, cross_border, dormant_reactivation,
                 frequency, profile_mismatch, new_beneficiaries):
        settings = getattr(config, rule.__name__)
        if settings.enabled:
            hits.extend(rule(tx, profile, settings))
    return hits
