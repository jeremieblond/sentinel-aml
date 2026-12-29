"""Statistical indicators: "unusual compared with a baseline", nothing more.

All three use the robust z-score (median and median absolute deviation, on a log
scale), which stays reliable when the baseline itself contains a few extreme values.
It is explainable to an analyst, unlike a black-box model, and needs no training.
An outlier is not evidence of wrongdoing: total points are capped in the configuration.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..rules_config import Statistics
from .base import STATISTICAL, Hit, eur, make_hit, severity

MIN_SPREAD = 0.15   # floor, so that very regular customers do not trigger on small changes
MAX_HISTORY = 250


def robust_z(value: float, baseline: np.ndarray) -> tuple[float, float]:
    logs = np.log(baseline)
    middle = np.median(logs)
    spread = max(1.4826 * np.median(np.abs(logs - middle)), MIN_SPREAD)
    return float((np.log(value) - middle) / spread), float(np.exp(middle))


def amount_outlier(tx: pd.DataFrame, c) -> list[Hit]:
    hits = []
    for direction, label in (("in", "incoming"), ("out", "outgoing")):
        side = tx[tx["direction"] == direction]
        amounts = side["amount_eur"].to_numpy()
        for i in np.flatnonzero(amounts >= c.min_amount_eur):
            if i < c.min_history:
                continue
            z, usual = robust_z(amounts[i], amounts[max(0, i - MAX_HISTORY):i])
            if z >= c.robust_z:
                hits.append(make_hit(
                    "amount_outlier", STATISTICAL, "Amount far from the customer's own history",
                    f"{eur(amounts[i])} {label}, against a median of {eur(usual)} in earlier "
                    f"{label} transactions (robust z-score {z:.1f}).",
                    {"amount_eur": float(amounts[i]), "median_eur": round(usual, 2), "robust_z": round(z, 1)},
                    {"robust_z": c.robust_z, "min_history": c.min_history},
                    severity(z, c.robust_z, c.robust_z * 2), side.iloc[[i]]))
    return hits


def weekly_volume_outlier(tx: pd.DataFrame, c) -> list[Hit]:
    week = tx["when"].dt.to_period("W-SUN").dt.start_time
    totals = tx.groupby(week)["amount_eur"].sum()
    hits = []
    for i in range(c.min_weeks, len(totals)):
        value = totals.iloc[i]
        if value < c.min_amount_eur:
            continue
        z, usual = robust_z(value, totals.iloc[max(0, i - 52):i].to_numpy())
        if z >= c.robust_z:
            hits.append(make_hit(
                "weekly_volume_outlier", STATISTICAL, "Weekly volume far from the customer's own history",
                f"{eur(value)} in the week of {totals.index[i]:%Y-%m-%d}, against a median active week "
                f"of {eur(usual)} (robust z-score {z:.1f}).",
                {"week_eur": round(float(value), 2), "median_week_eur": round(usual, 2), "robust_z": round(z, 1)},
                {"robust_z": c.robust_z, "min_weeks": c.min_weeks},
                severity(z, c.robust_z, c.robust_z * 2), tx[week == totals.index[i]]))
    return hits


def peer_group_outliers(frame: pd.DataFrame, segments: dict[str, str | None], c) -> dict[str, list[Hit]]:
    """Busiest 30 days of each customer, compared with customers of the same segment."""
    peaks: dict[str, tuple[float, pd.DataFrame]] = {}
    for customer, tx in frame.groupby("customer_id"):
        if not segments.get(customer):
            continue
        times, amounts = tx["when"].to_numpy(), tx["amount_eur"].to_numpy()
        ends = np.searchsorted(times, times + np.timedelta64(30, "D"), side="right")
        totals = np.concatenate([[0], np.cumsum(amounts)])
        sums = totals[ends] - totals[:-1]
        best = int(np.argmax(sums))
        peaks[customer] = (float(sums[best]), tx.iloc[best:ends[best]])
    result: dict[str, list[Hit]] = {}
    for customer, (value, rows) in peaks.items():
        segment = segments[customer]
        peers = np.array([p for other, (p, _) in peaks.items()
                          if other != customer and segments[other] == segment])
        if len(peers) < c.min_peers:
            continue
        z, usual = robust_z(value, peers)
        if z >= c.robust_z:
            result[customer] = [make_hit(
                "peer_group_outlier", STATISTICAL, "Volume far from comparable customers",
                f"Busiest 30 days: {eur(value)}, against a median of {eur(usual)} for {len(peers)} "
                f"other customers in the segment '{segment}' (robust z-score {z:.1f}).",
                {"peak_30_days_eur": round(value, 2), "peer_median_eur": round(usual, 2),
                 "peers": len(peers), "robust_z": round(z, 1)},
                {"robust_z": c.robust_z, "min_peers": c.min_peers},
                severity(z, c.robust_z, c.robust_z * 2),
                rows[rows["amount_eur"] >= rows["amount_eur"].quantile(0.5)])]
    return result


def run(tx: pd.DataFrame, config: Statistics) -> list[Hit]:
    hits: list[Hit] = []
    if config.amount_outlier.enabled:
        hits += amount_outlier(tx, config.amount_outlier)
    if config.weekly_volume_outlier.enabled:
        hits += weekly_volume_outlier(tx, config.weekly_volume_outlier)
    return hits
