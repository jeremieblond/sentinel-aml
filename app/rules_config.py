"""Typed, bounded model of config/detection.yaml.

Unknown keys and out-of-range numbers are refused, so neither a typo in the file
nor a mistake on the "Detection rules" page can silently disable a control.
"""
from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Indicator(_Strict):
    enabled: bool = True
    points: float = Field(ge=0, le=60)


Eur = Field(ge=0, le=10_000_000)
Hours = Field(ge=1, le=720)
Days = Field(ge=1, le=730)
Count = Field(ge=2, le=1000)
Z = Field(ge=2, le=20)


class Structuring(_Indicator):
    window_hours: int = Hours
    review_threshold_eur: float = Field(ge=100, le=10_000_000)
    near_threshold_ratio: float = Field(ge=0.5, lt=1)
    near_threshold_min_count: int = Count
    smurfing_min_count: int = Count
    smurfing_min_counterparties: int = Field(ge=1, le=1000)
    smurfing_max_variation: float = Field(gt=0, le=1)


class RapidMovement(_Indicator):
    window_hours: int = Hours
    min_inflow_eur: float = Eur
    outflow_ratio: float = Field(gt=0, le=1)


class CrossBorder(_Indicator):
    lookback_days: int = Days
    min_amount_eur: float = Eur


class Dormant(_Indicator):
    inactivity_days: int = Days
    activity_window_days: int = Days
    min_amount_eur: float = Eur


class Frequency(_Indicator):
    window_days: int = Days
    min_count: int = Count
    baseline_multiple: float = Field(ge=1, le=100)


class ProfileMismatch(_Indicator):
    window_days: int = Days
    volume_multiple: float = Field(ge=1, le=100)


class NewBeneficiaries(_Indicator):
    window_days: int = Days
    min_new_beneficiaries: int = Count
    min_total_eur: float = Eur
    min_history_days: int = Field(ge=0, le=730)


class Rules(_Strict):
    structuring: Structuring
    rapid_movement: RapidMovement
    cross_border: CrossBorder
    dormant_reactivation: Dormant
    frequency: Frequency
    profile_mismatch: ProfileMismatch
    new_beneficiaries: NewBeneficiaries


class AmountOutlier(_Indicator):
    min_history: int = Field(ge=8, le=1000)
    robust_z: float = Z
    min_amount_eur: float = Eur


class WeeklyOutlier(_Indicator):
    min_weeks: int = Field(ge=6, le=104)
    robust_z: float = Z
    min_amount_eur: float = Eur


class PeerOutlier(_Indicator):
    min_peers: int = Field(ge=5, le=1000)
    robust_z: float = Z


class Statistics(_Strict):
    max_total_points: float = Field(ge=0, le=40)
    amount_outlier: AmountOutlier
    weekly_volume_outlier: WeeklyOutlier
    peer_group_outlier: PeerOutlier


class Context(_Strict):
    incomplete_profile_points: float = Field(ge=0, le=40)
    text_integrity_points: float = Field(ge=0, le=40)


class Scoring(_Strict):
    high_from: int = Field(ge=2, le=100)
    medium_from: int = Field(ge=1, le=99)

    @model_validator(mode="after")
    def _ordered(self):
        if self.medium_from >= self.high_from:
            raise ValueError("medium_from must be lower than high_from")
        return self


class Evidence(_Strict):
    insufficient_missing_fields: int = Field(ge=1, le=6)


class Alerting(_Strict):
    merge_gap_days: int = Field(ge=0, le=60)


class Workflow(_Strict):
    second_person_for_high_risk: bool
    second_person_when_insufficient: bool


class DetectionConfig(_Strict):
    rules: Rules
    statistics: Statistics
    context: Context
    scoring: Scoring
    evidence: Evidence
    alerting: Alerting
    workflow: Workflow
    fx_to_eur: dict[str, float]

    @model_validator(mode="after")
    def _fx(self):
        if self.fx_to_eur.get("EUR") != 1.0:
            raise ValueError("fx_to_eur must contain EUR: 1.0")
        if any(rate <= 0 for rate in self.fx_to_eur.values()):
            raise ValueError("exchange rates must be positive")
        return self


def load_default(path: Path) -> DetectionConfig:
    return DetectionConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
