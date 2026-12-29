"""The only shape an analysis may take.

There is deliberately no field for a risk score and no "close" option: the AI has no
way to express either, so nothing downstream has to remember to ignore it.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


Text = Field(min_length=3, max_length=700)


class Statement(_Strict):
    statement: str = Text
    evidence_refs: list[str] = Field(min_length=1, max_length=20)


class Hypothesis(_Strict):
    statement: str = Text
    how_to_verify: str = Text


class MissingItem(_Strict):
    item: str = Text
    why_it_matters: str = Text


class Check(_Strict):
    check: str = Text
    reason: str = Text


class Uncertainty(_Strict):
    level: Literal["low", "medium", "high"]
    reasons: list[str] = Field(min_length=1, max_length=8)


class Analysis(_Strict):
    summary: str = Field(min_length=20, max_length=1500)
    why_generated: list[Statement] = Field(min_length=1, max_length=10)
    supporting_evidence: list[Statement] = Field(min_length=1, max_length=12)
    possible_legitimate_explanations: list[Hypothesis] = Field(max_length=6)
    missing_information: list[MissingItem] = Field(max_length=12)
    suggested_checks: list[Check] = Field(min_length=1, max_length=10)
    uncertainty: Uncertainty
    suggested_next_step: Literal["analyst_review", "request_information",
                                 "escalate_for_human_review", "continue_monitoring"]


def api_schema() -> dict:
    """JSON schema for structured outputs. Length limits are removed because the API
    does not enforce them; Pydantic checks them when the answer comes back."""
    def clean(node):
        if isinstance(node, dict):
            drop = {"minLength", "maxLength", "minItems", "maxItems", "title", "description"}
            return {k: ({n: clean(v) for n, v in node[k].items()} if k in {"properties", "$defs"} else clean(node[k]))
                    for k in node if k not in drop}
        return [clean(x) for x in node] if isinstance(node, list) else node
    return clean(Analysis.model_json_schema())
