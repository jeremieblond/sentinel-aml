"""Illustrative risk score: a weighted sum of indicators, NOT a probability.

The score is computed here, before the AI is called and without any input from it.
"""
from __future__ import annotations

from .detection.base import CONTEXT, RULE, STATISTICAL, Hit
from .rules_config import DetectionConfig

NOTE = ("Illustrative weighted score, not a probability: it has not been statistically "
        "calibrated or validated.")


def points_for(hit: Hit, config: DetectionConfig) -> float:
    if hit.kind == RULE:
        return getattr(config.rules, hit.code).points
    if hit.kind == STATISTICAL:
        return getattr(config.statistics, hit.code).points
    return {"incomplete_profile": config.context.incomplete_profile_points,
            "text_integrity": config.context.text_integrity_points}[hit.code]


def score(hits: list[Hit], config: DetectionConfig) -> dict:
    strongest: dict[str, Hit] = {}
    for hit in hits:   # one indicator counts once, at its strongest severity
        if hit.code not in strongest or hit.severity > strongest[hit.code].severity:
            strongest[hit.code] = hit
    lines = []
    for hit in strongest.values():
        maximum = points_for(hit, config)
        lines.append({"code": hit.code, "kind": hit.kind, "name": hit.name, "max_points": maximum,
                      "severity": hit.severity, "points": round(maximum * hit.severity, 1), "capped": False})
    cap = config.statistics.max_total_points
    statistical = [line for line in lines if line["kind"] == STATISTICAL]
    raw = sum(line["points"] for line in statistical)
    if raw > cap:
        for line in statistical:
            line["points"] = round(line["points"] * cap / raw, 1)
            line["capped"] = True
    order = {RULE: 0, STATISTICAL: 1, CONTEXT: 2}
    lines.sort(key=lambda line: (order[line["kind"]], -line["points"]))
    subtotal = round(sum(line["points"] for line in lines), 1)
    total = min(100, int(subtotal + 0.5))
    if total >= config.scoring.high_from:
        category = "High"
    elif total >= config.scoring.medium_from:
        category = "Medium"
    else:
        category = "Low"
    top = sorted(lines, key=lambda line: -line["points"])[:3]
    explanation = (
        f"{len(lines)} indicator(s) add up to {subtotal:g} points"
        + (", limited to 100. " if subtotal > 100 else ". ") + "Largest contribution(s): "
        + ", ".join(f"{line['name'].lower()} ({line['points']:g})" for line in top)
        + f". {category} risk: High starts at {config.scoring.high_from}, Medium at {config.scoring.medium_from}."
        + (f" Statistical indicators were limited to {cap:g} points in total." if raw > cap else ""))
    return {"value": total, "category": category, "contributions": lines, "subtotal": subtotal,
            "explanation": explanation, "note": NOTE,
            "bands": {"high_from": config.scoring.high_from, "medium_from": config.scoring.medium_from}}
