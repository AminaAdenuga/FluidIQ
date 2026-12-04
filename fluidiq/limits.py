"""Comparison of measurements against configured reference limits.

The status vocabulary is deliberately descriptive ("within configured range")
rather than evaluative ("compliant", "safe"). A configured limit is whatever the
user entered; FluidIQ cannot know whether it is the applicable requirement.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pandas as pd

from .config import PARAMETERS
from .units import format_value, from_canonical, to_canonical

WITHIN = "Within configured range"
BELOW = "Below configured range"
ABOVE = "Above configured range"
REVIEW = "Requires review"
NO_LIMIT = "No reference limit configured"


@dataclass
class LimitResult:
    status: str
    explanation: str
    limit_id: int | None = None
    lower: float | None = None       # expressed in the measurement's unit
    upper: float | None = None
    unit: str | None = None
    is_synthetic: bool = False
    reference_source: str | None = None


def select_limit(
    limits: pd.DataFrame, category: str, parameter: str, on_date: str | date | None
) -> pd.Series | None:
    """Pick the active limit with the latest effective date on or before ``on_date``.

    If the measurement has no date, the most recent active limit is used.
    """
    if limits is None or limits.empty:
        return None
    cand = limits[(limits["fluid_category"] == category) & (limits["parameter"] == parameter)]
    if "active" in cand:
        cand = cand[cand["active"] == 1]
    if cand.empty:
        return None
    if on_date:
        d = str(on_date)[:10]
        dated = cand[cand["effective_date"] <= d]
        if dated.empty:
            return None
        cand = dated
    return cand.sort_values(["effective_date", "limit_id"]).iloc[-1]


def _fmt_limits(parameter: str, lower: float | None, upper: float | None, unit: str) -> str:
    if lower is not None and upper is not None:
        return f"{format_value(parameter, lower)}–{format_value(parameter, upper)} {unit}"
    if lower is not None:
        return f"≥ {format_value(parameter, lower)} {unit}"
    return f"≤ {format_value(parameter, upper)} {unit}"


def evaluate(
    parameter: str,
    value: float | None,
    unit: str | None,
    category: str,
    measured_at: str | None,
    limits: pd.DataFrame,
) -> LimitResult:
    limit = select_limit(limits, category, parameter, measured_at)
    if limit is None:
        return LimitResult(NO_LIMIT, f"No active {parameter} limit is configured for {category}"
                           + (f" effective on {str(measured_at)[:10]}." if measured_at else "."))
    lower_c = to_canonical(parameter, _num(limit["lower_limit"]), limit["unit"])
    upper_c = to_canonical(parameter, _num(limit["upper_limit"]), limit["unit"])
    display_unit = unit if unit in PARAMETERS[parameter].units else limit["unit"]
    lower_d = from_canonical(parameter, lower_c, display_unit)
    upper_d = from_canonical(parameter, upper_c, display_unit)
    base = dict(
        limit_id=int(limit["limit_id"]), lower=lower_d, upper=upper_d, unit=display_unit,
        is_synthetic=bool(limit["is_synthetic"]), reference_source=limit["reference_source"],
    )
    if value is None or pd.isna(value):
        return LimitResult(REVIEW, "No usable numeric value to compare with the configured limit.", **base)
    v_c = to_canonical(parameter, value, unit)
    if v_c is None:
        return LimitResult(REVIEW, f"Unit '{unit}' cannot be converted for comparison with the "
                                   f"limit expressed in {limit['unit']}.", **base)
    rng = _fmt_limits(parameter, lower_d, upper_d, display_unit)
    tag = " (synthetic demonstration limit)" if base["is_synthetic"] else ""
    if lower_c is not None and v_c < lower_c:
        return LimitResult(BELOW, f"{format_value(parameter, value)} {unit} is below the configured "
                                  f"range {rng}{tag}.", **base)
    if upper_c is not None and v_c > upper_c:
        return LimitResult(ABOVE, f"{format_value(parameter, value)} {unit} is above the configured "
                                  f"range {rng}{tag}.", **base)
    return LimitResult(WITHIN, f"{format_value(parameter, value)} {unit} lies within the configured "
                               f"range {rng}{tag}.", **base)


def _num(v: object) -> float | None:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    return float(v)


def evaluate_frame(measurements: pd.DataFrame, limits: pd.DataFrame) -> pd.DataFrame:
    """Add limit_status, limit_explanation, limit_range and limit_synthetic columns."""
    df = measurements.copy()
    if df.empty:
        for c in ("limit_status", "limit_explanation", "limit_range", "limit_synthetic"):
            df[c] = pd.Series(dtype=object)
        return df
    results = [
        evaluate(p, v, u, c, d, limits)
        for p, v, u, c, d in zip(df["parameter"], df["value"], df["unit"], df["fluid_category"],
                                 df["measured_at"])
    ]
    df["limit_status"] = [r.status for r in results]
    df["limit_explanation"] = [r.explanation for r in results]
    df["limit_range"] = [
        _fmt_limits(p, r.lower, r.upper, r.unit) if r.limit_id is not None else "—"
        for p, r in zip(df["parameter"], results)
    ]
    df["limit_synthetic"] = [r.is_synthetic for r in results]
    return df
