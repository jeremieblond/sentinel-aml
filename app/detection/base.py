"""Shared pieces of the detection engine."""
from __future__ import annotations

import sqlite3
from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

RULE, STATISTICAL, CONTEXT = "deterministic_rule", "statistical_indicator", "context"


@dataclass
class Hit:
    """One indicator that fired, with everything needed to verify it by hand."""
    code: str
    kind: str
    name: str
    finding: str
    observed: dict
    threshold: dict
    severity: float           # 0..1, share of the configured points
    txn_ids: list[str]
    start: str
    end: str

    def as_dict(self) -> dict:
        return asdict(self)


def severity(value: float, threshold: float, strong: float) -> float:
    """60% of the points at the threshold, rising to 100% at the 'strong' level."""
    if strong <= threshold:
        return 1.0
    return round(0.6 + 0.4 * float(np.clip((value - threshold) / (strong - threshold), 0, 1)), 3)


def eur(value: float) -> str:
    return f"EUR {value:,.0f}"


def make_hit(code: str, kind: str, name: str, finding: str, observed: dict, threshold: dict,
             sev: float, rows: pd.DataFrame) -> Hit:
    return Hit(code, kind, name, finding, observed, threshold, sev,
               rows["transaction_id"].tolist(),
               rows["when"].min().isoformat(), rows["when"].max().isoformat())


def windows(rows: pd.DataFrame, span: pd.Timedelta, test, merge: bool = True) -> list[pd.DataFrame]:
    """Slide a window over time-sorted rows and keep the windows passing `test`.

    merge=True joins overlapping windows into one longer episode. merge=False keeps
    separate windows that never exceed `span`, for rules whose test is a ratio or a
    rate and would no longer be true for the joined period."""
    times = rows["when"].to_numpy()
    if len(times) == 0:
        return []
    ends = np.searchsorted(times, times + span.to_numpy(), side="right")
    episodes: list[list[int]] = []
    for start, end in enumerate(ends):
        overlaps = bool(episodes) and start < episodes[-1][1]
        if overlaps and (not merge or end <= episodes[-1][1]):
            continue
        if test(rows.iloc[start:end]):
            if overlaps:
                episodes[-1][1] = end
            else:
                episodes.append([start, end])
    return [rows.iloc[a:b] for a, b in episodes]


def load_transactions(conn: sqlite3.Connection, fx: dict[str, float],
                      customer_id: str | None = None) -> pd.DataFrame:
    """Load transactions and derive EUR amount, direction and counterparty."""
    frame = pd.read_sql_query(
        "SELECT t.transaction_id, t.customer_id, t.booked_at, t.amount, t.currency, t.sender_account,"
        " t.beneficiary_account, t.origin_country, t.destination_country, t.transaction_type,"
        " t.description, c.accounts FROM transactions t JOIN customers c USING(customer_id)"
        " WHERE ? IS NULL OR t.customer_id=?", conn, params=(customer_id, customer_id))
    if frame.empty:
        return frame
    frame["when"] = pd.to_datetime(frame["booked_at"], format="ISO8601")
    frame["amount_eur"] = (frame["amount"] * frame["currency"].map(fx)).round(2)
    frame = frame.sort_values(["customer_id", "when", "transaction_id"], ignore_index=True)

    inferred: dict[str, str] = {}
    for customer, group in frame[frame["accounts"] == ""].groupby("customer_id"):
        # No declared account: infer it only if one account is in every transaction.
        sides = pd.concat([group["sender_account"], group["beneficiary_account"]])
        counts = sides.value_counts()
        if len(group) >= 2 and counts.iloc[0] == len(group) and (counts == len(group)).sum() == 1:
            inferred[customer] = counts.index[0]

    direction, counterparty, country, was_inferred = [], [], [], []
    for r in frame.itertuples(index=False):
        own = {a for a in r.accounts.split(";") if a} or {inferred.get(r.customer_id)} - {None}
        out, into = r.sender_account in own, r.beneficiary_account in own
        if out and into:
            values = ("internal", r.beneficiary_account, r.destination_country)
        elif out:
            values = ("out", r.beneficiary_account, r.destination_country)
        elif into:
            values = ("in", r.sender_account, r.origin_country)
        else:
            values = ("unknown", r.beneficiary_account, r.destination_country)
        direction.append(values[0])
        counterparty.append(values[1])
        country.append(values[2])
        was_inferred.append(not r.accounts and r.customer_id in inferred)
    frame["direction"], frame["counterparty"] = direction, counterparty
    frame["counter_country"], frame["account_inferred"] = country, was_inferred
    return frame
