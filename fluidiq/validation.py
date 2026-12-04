"""FluidIQ data validation engine.

Detection (``detect_issues``) is a pure function over a measurement DataFrame,
which keeps it reusable and testable. ``run_validation`` persists the result
into ``validation_flags`` without ever touching measurement values.

Review actions (confirm / correct / retain / exclude / reinstate) are the only
way a flagged measurement changes state, and each one is audited.
"""
from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import database as db
from .config import (
    APPLICABLE_PARAMETERS,
    EXCLUSION_SCOPES,
    FLAG_TYPES,
    OUTLIER_MIN_N,
    OUTLIER_Z_THRESHOLD,
    PARAMETERS,
)
from .limits import ABOVE, BELOW, evaluate
from .units import format_value, is_known_unit

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Flag:
    measurement_id: int
    flag_type: str
    severity: str
    reason: str

    @property
    def label(self) -> str:
        return FLAG_TYPES.get(self.flag_type, self.flag_type)


# --------------------------------------------------------------------------
# Individual checks
# --------------------------------------------------------------------------

def check_values(df: pd.DataFrame) -> list[Flag]:
    """Missing values, invalid numeric entries and physically implausible values."""
    flags: list[Flag] = []
    for row in df.itertuples(index=False):
        mid = int(row.measurement_id)
        raw = row.raw_value
        if raw is None or (isinstance(raw, float) and np.isnan(raw)) or str(raw).strip() == "":
            if pd.isna(row.value):
                flags.append(Flag(mid, "MISSING_VALUE", "High",
                                  f"No value was recorded for {row.parameter}."))
            continue
        if pd.isna(row.value):
            text = str(raw).strip()
            if text[:1] in "<>":
                why = (f"Entry '{text}' is a qualified/censored result (e.g. below detection limit) "
                       "and cannot be used numerically. Record the reporting limit in comments and "
                       "decide how it should be treated.")
            else:
                why = f"Entry '{text}' is not a valid number."
            flags.append(Flag(mid, "INVALID_NUMERIC", "High", why))
            continue
        spec = PARAMETERS[row.parameter]
        cv = row.canonical_value
        if cv is None or pd.isna(cv):
            continue
        too_low = spec.plausible_min is not None and cv < spec.plausible_min
        too_high = spec.plausible_max is not None and cv > spec.plausible_max
        if too_low or too_high:
            bound = (f"below the plausible minimum of {format_value(row.parameter, spec.plausible_min)}"
                     if too_low else
                     f"above the plausible maximum of {format_value(row.parameter, spec.plausible_max)}")
            flags.append(Flag(
                mid, "IMPLAUSIBLE", "High",
                f"{format_value(row.parameter, cv)} {spec.canonical_unit} is {bound} "
                f"{spec.canonical_unit}. Basis: {spec.plausibility_basis}",
            ))
    return flags


def check_units_and_dates(df: pd.DataFrame) -> list[Flag]:
    flags: list[Flag] = []
    for row in df.itertuples(index=False):
        mid = int(row.measurement_id)
        spec = PARAMETERS[row.parameter]
        unit = row.unit if isinstance(row.unit, str) else None
        if not unit:
            flags.append(Flag(mid, "UNIT_UNRECOGNISED", "Medium",
                              f"No unit recorded. Expected one of: {', '.join(spec.units)}."))
        elif not is_known_unit(row.parameter, unit):
            flags.append(Flag(mid, "UNIT_UNRECOGNISED", "Medium",
                              f"Unit '{unit}' is not recognised for {row.parameter}. "
                              f"Expected one of: {', '.join(spec.units)}. The value cannot be "
                              "compared with other results or limits until the unit is resolved."))
        elif unit != spec.canonical_unit:
            flags.append(Flag(mid, "UNIT_NONCANONICAL", "Low",
                              f"Recorded in {unit}; FluidIQ's standard unit for {row.parameter} is "
                              f"{spec.canonical_unit}. The stored value is unchanged; it is converted "
                              "only for comparisons."))
        if row.measured_at is None or (isinstance(row.measured_at, float) and np.isnan(row.measured_at)):
            flags.append(Flag(mid, "MISSING_DATE", "Low",
                              "No measurement date/time recorded; trend and limit-effective-date "
                              "comparisons fall back to the sample's dates."))
    return flags


def check_applicability(df: pd.DataFrame) -> list[Flag]:
    flags: list[Flag] = []
    for row in df.itertuples(index=False):
        allowed = APPLICABLE_PARAMETERS.get(row.fluid_category, list(PARAMETERS))
        if row.parameter not in allowed:
            flags.append(Flag(int(row.measurement_id), "NOT_APPLICABLE", "Low",
                              f"{row.parameter} is not a parameter FluidIQ expects for "
                              f"{row.fluid_category} samples. Verify the parameter and sample "
                              "category are correct."))
    return flags


def check_duplicates(df: pd.DataFrame) -> list[Flag]:
    """Exact duplicates and conflicting entries for the same sample/parameter/time."""
    flags: list[Flag] = []
    work = df[df["value"].notna()].copy()
    if work.empty:
        return flags
    work["k_time"] = work["measured_at"].fillna("")
    work["k_cv"] = work["canonical_value"].round(6)
    for _, grp in work.groupby(["sample_id", "parameter", "k_time"], dropna=False):
        if len(grp) < 2:
            continue
        grp = grp.sort_values("measurement_id")
        first_by_value: dict[float | str, int] = {}
        for row in grp.itertuples(index=False):
            key = row.k_cv if not pd.isna(row.k_cv) else f"{row.value}|{row.unit}"
            if key in first_by_value:
                flags.append(Flag(int(row.measurement_id), "DUPLICATE", "Medium",
                                  f"Identical to measurement #{first_by_value[key]} (same sample, "
                                  "parameter, date/time and value). Confirm whether this is a "
                                  "repeated entry or a genuine replicate."))
            else:
                first_by_value[key] = int(row.measurement_id)
        if len(first_by_value) > 1 and grp["k_time"].iloc[0]:
            vals = ", ".join(
                f"{format_value(r.parameter, r.value)} {r.unit or ''}".strip()
                for r in grp.drop_duplicates("k_cv").itertuples(index=False)
            )
            for row in grp.itertuples(index=False):
                flags.append(Flag(int(row.measurement_id), "POSSIBLE_DUPLICATE", "Low",
                                  f"{len(grp)} entries share the same sample, parameter and "
                                  f"date/time but differ in value ({vals}). Confirm whether they are "
                                  "intentional replicates or a data-entry error."))
    return flags


def robust_z_scores(values: pd.Series) -> pd.Series | None:
    """Modified z-scores (Iglewicz & Hoaglin). Returns None if dispersion is zero."""
    x = values.astype(float)
    med = x.median()
    mad = (x - med).abs().median()
    if mad > 0:
        return 0.6745 * (x - med) / mad
    mean_ad = (x - med).abs().mean()
    if mean_ad > 0:
        return (x - med) / (1.253314 * mean_ad)
    return None


def check_outliers(df: pd.DataFrame) -> list[Flag]:
    """Robust outlier screen within each (fluid category, parameter) group."""
    flags: list[Flag] = []
    usable = df[df["canonical_value"].notna()]
    if "excluded_scope" in usable:
        usable = usable[usable["excluded_scope"].fillna("") != "All analyses"]
    for (cat, param), grp in usable.groupby(["fluid_category", "parameter"]):
        spec = PARAMETERS[param]
        plausible = grp["canonical_value"].between(
            spec.plausible_min if spec.plausible_min is not None else -np.inf,
            spec.plausible_max if spec.plausible_max is not None else np.inf,
        )
        grp = grp[plausible]
        if len(grp) < OUTLIER_MIN_N:
            continue
        z = robust_z_scores(grp["canonical_value"])
        if z is None:
            continue
        med = grp["canonical_value"].median()
        for row, score in zip(grp.itertuples(index=False), z):
            if abs(score) > OUTLIER_Z_THRESHOLD:
                flags.append(Flag(
                    int(row.measurement_id), "STAT_OUTLIER", "Medium" if abs(score) > 7 else "Low",
                    f"{format_value(param, row.canonical_value)} {spec.canonical_unit} is unusual "
                    f"relative to {len(grp)} {param} results for {cat} (median "
                    f"{format_value(param, med)} {spec.canonical_unit}; robust z = {score:.1f}, "
                    f"threshold ±{OUTLIER_Z_THRESHOLD}). This is a statistical screen only and does "
                    "not mean the value is wrong.",
                ))
    return flags


def check_limits(df: pd.DataFrame, limits: pd.DataFrame) -> list[Flag]:
    flags: list[Flag] = []
    if limits is None or limits.empty:
        return flags
    for row in df.itertuples(index=False):
        if pd.isna(row.value):
            continue
        res = evaluate(row.parameter, row.value, row.unit, row.fluid_category, row.measured_at, limits)
        if res.status == ABOVE:
            flags.append(Flag(int(row.measurement_id), "ABOVE_LIMIT", "Medium", res.explanation))
        elif res.status == BELOW:
            flags.append(Flag(int(row.measurement_id), "BELOW_LIMIT", "Medium", res.explanation))
    return flags


def detect_issues(measurements: pd.DataFrame, limits: pd.DataFrame | None = None) -> list[Flag]:
    """Run every check and return the combined list of flags."""
    if measurements is None or measurements.empty:
        return []
    flags: list[Flag] = []
    flags += check_values(measurements)
    flags += check_units_and_dates(measurements)
    flags += check_applicability(measurements)
    flags += check_duplicates(measurements)
    flags += check_outliers(measurements)
    flags += check_limits(measurements, limits if limits is not None else pd.DataFrame())
    # One flag per (measurement, type)
    unique: dict[tuple[int, str], Flag] = {}
    for f in flags:
        unique.setdefault((f.measurement_id, f.flag_type), f)
    return list(unique.values())


# --------------------------------------------------------------------------
# Persistence
# --------------------------------------------------------------------------

def sync_flags(conn: sqlite3.Connection, detected: list[Flag]) -> dict[str, int]:
    """Reconcile detected flags with stored flags.

    * new condition -> new Open flag
    * condition still present and Open -> reason refreshed
    * condition already reviewed (Resolved, not superseded) -> left as reviewed
    * Open flag whose condition is gone -> marked Cleared (kept for history)
    """
    existing = conn.execute(
        "SELECT flag_id, measurement_id, flag_type, status FROM validation_flags WHERE superseded = 0"
    ).fetchall()
    open_map = {(r["measurement_id"], r["flag_type"]): r["flag_id"] for r in existing if r["status"] == "Open"}
    resolved = {(r["measurement_id"], r["flag_type"]) for r in existing if r["status"] == "Resolved"}
    ts = db.now_ts()
    detected_keys = set()
    added = refreshed = 0
    for f in detected:
        key = (f.measurement_id, f.flag_type)
        detected_keys.add(key)
        if key in open_map:
            conn.execute("UPDATE validation_flags SET reason = ?, severity = ? WHERE flag_id = ?",
                         (f.reason, f.severity, open_map[key]))
            refreshed += 1
        elif key in resolved:
            continue
        else:
            conn.execute(
                """INSERT INTO validation_flags(measurement_id, flag_type, severity, reason, status,
                       detected_at) VALUES (?, ?, ?, ?, 'Open', ?)""",
                (f.measurement_id, f.flag_type, f.severity, f.reason, ts),
            )
            added += 1
    cleared = 0
    for key, fid in open_map.items():
        if key not in detected_keys:
            conn.execute(
                """UPDATE validation_flags SET status = 'Cleared', resolved_at = ?,
                       resolution = 'Condition no longer detected on re-validation' WHERE flag_id = ?""",
                (ts, fid),
            )
            cleared += 1
    return {"added": added, "refreshed": refreshed, "cleared": cleared}


def run_validation(conn: sqlite3.Connection) -> dict[str, int]:
    """Validate every stored measurement and persist flags. Measurement values are not changed."""
    measurements = db.list_measurements(conn)
    limits = db.list_reference_limits(conn, active_only=True)
    detected = detect_issues(measurements, limits)
    with db.transaction(conn):
        summary = sync_flags(conn, detected)
    summary["detected"] = len(detected)
    summary["open"] = conn.execute(
        "SELECT COUNT(*) FROM validation_flags WHERE status = 'Open' AND superseded = 0").fetchone()[0]
    log.info("Validation run: %s", summary)
    return summary


# --------------------------------------------------------------------------
# Review actions
# --------------------------------------------------------------------------

REVIEW_ACTIONS = ["Confirm", "Correct", "Retain with explanation", "Exclude from analysis", "Reinstate"]


def _resolve_open_flags(conn: sqlite3.Connection, measurement_id: int, resolution: str) -> int:
    return conn.execute(
        """UPDATE validation_flags SET status = 'Resolved', resolution = ?, resolved_at = ?
           WHERE measurement_id = ? AND status = 'Open' AND superseded = 0""",
        (resolution, db.now_ts(), int(measurement_id)),
    ).rowcount


def review_measurement(
    conn: sqlite3.Connection,
    measurement_id: int,
    action: str,
    reason: str,
    reviewer: str | None = None,
    revised_value: object = None,
    revised_unit: str | None = None,
    exclusion_scope: str | None = None,
) -> dict[str, object]:
    """Apply a review decision to a measurement. Every action requires a reason."""
    m = db.get_measurement(conn, measurement_id)
    if m is None:
        raise db.RecordNotFoundError(f"Measurement {measurement_id} was not found.")
    reason = (reason or "").strip()
    if not reason:
        raise db.InputError("Please provide a reason / explanation for this review decision.")
    who = (reviewer or "").strip() or None
    prev_status = m["review_status"]
    with db.transaction(conn):
        if action == "Confirm":
            n = _resolve_open_flags(conn, measurement_id, f"Confirmed: {reason}")
            db.set_review_status(conn, measurement_id, "Confirmed", reason, None, commit=False)
            db.log_audit(conn, "measurement", measurement_id, "CONFIRM", "review_status",
                         prev_status, "Confirmed", reason, who)
        elif action == "Correct":
            changes: dict[str, object] = {}
            if revised_value is not None and str(revised_value).strip() != "":
                changes["value"] = revised_value
            if revised_unit:
                changes["unit"] = revised_unit
            if not changes:
                raise db.InputError("Provide a revised value and/or unit for a correction.")
            n = _resolve_open_flags(conn, measurement_id, f"Corrected: {reason}")
            changed = db.update_measurement(conn, measurement_id, changes, reason, who,
                                            action="CORRECT", commit=False)
            if not changed:
                raise db.InputError("The revised value and unit are identical to the current ones.")
            db.set_review_status(conn, measurement_id, "Corrected", reason, None, commit=False)
            db.log_audit(conn, "measurement", measurement_id, "REVIEW", "review_status",
                         prev_status, "Corrected", reason, who)
        elif action == "Retain with explanation":
            n = _resolve_open_flags(conn, measurement_id, f"Retained: {reason}")
            db.set_review_status(conn, measurement_id, "Retained", reason, None, commit=False)
            db.log_audit(conn, "measurement", measurement_id, "RETAIN", "review_status",
                         prev_status, "Retained", reason, who)
        elif action == "Exclude from analysis":
            scope = exclusion_scope or "All analyses"
            if scope not in EXCLUSION_SCOPES:
                raise db.InputError(f"Unknown exclusion scope '{scope}'.")
            n = _resolve_open_flags(conn, measurement_id, f"Excluded ({scope}): {reason}")
            db.set_review_status(conn, measurement_id, "Excluded", reason, scope, commit=False)
            db.log_audit(conn, "measurement", measurement_id, "EXCLUDE", "excluded_scope",
                         m["excluded_scope"], scope, reason, who)
        elif action == "Reinstate":
            n = 0
            db.set_review_status(conn, measurement_id, "Unreviewed", reason, None, commit=False)
            db.log_audit(conn, "measurement", measurement_id, "REINSTATE", "review_status",
                         prev_status, "Unreviewed", reason, who)
        else:
            raise db.InputError(f"Unknown review action '{action}'.")
    run_validation(conn)
    return {"action": action, "flags_resolved": n}
