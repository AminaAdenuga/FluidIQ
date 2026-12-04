"""Analytical functions: KPIs, descriptive statistics, relationships, sample summaries.

All results are computed from stored records. Statistics are reported with
their sample sizes; relationships are described as associations only.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from . import database as db
from .config import CORRELATION_MIN_PAIRS, FLAG_TYPES, PARAMETERS
from .limits import ABOVE, BELOW, NO_LIMIT, REVIEW, WITHIN, evaluate_frame
from .units import format_value


def dashboard_kpis(conn: sqlite3.Connection, samples: pd.DataFrame, measurements: pd.DataFrame) -> dict:
    """KPIs computed from the (already filtered) sample and measurement frames."""
    sample_ids = set(samples["sample_id"]) if not samples.empty else set()
    with_meas = set(measurements["sample_id"]) if not measurements.empty else set()
    flags = db.list_flags(conn, status="Open")
    if not flags.empty:
        flags = flags[flags["measurement_id"].isin(measurements["measurement_id"])] \
            if not measurements.empty else flags.iloc[0:0]
    inc = db.incomplete_samples(conn)
    inc = inc[inc["sample_id"].isin(sample_ids)] if not inc.empty else inc
    missing_vals = int(measurements["value"].isna().sum()) if not measurements.empty else 0
    return {
        "total_samples": len(sample_ids),
        "total_measurements": len(measurements),
        "awaiting_analysis": len(sample_ids - with_meas),
        "requiring_review": int(flags["measurement_id"].nunique()) if not flags.empty else 0,
        "missing_or_incomplete": missing_vals + len(inc),
        "missing_values": missing_vals,
        "incomplete_samples": len(inc),
        "categories": int(samples["fluid_category"].nunique()) if not samples.empty else 0,
    }


def descriptive_stats(measurements: pd.DataFrame) -> pd.DataFrame:
    """Per-parameter descriptive statistics in the parameter's standard unit."""
    rows = []
    if measurements.empty:
        return pd.DataFrame()
    for param, grp in measurements.groupby("parameter", sort=False):
        vals = grp["canonical_value"].dropna()
        n = len(vals)
        rows.append({
            "Parameter": param,
            "Unit": PARAMETERS[param].canonical_unit,
            "Records": len(grp),
            "n (usable)": n,
            "Missing / unusable": len(grp) - n,
            "Samples": grp["sample_id"].nunique(),
            "Mean": vals.mean() if n else np.nan,
            "Std dev": vals.std(ddof=1) if n > 1 else np.nan,
            "Min": vals.min() if n else np.nan,
            "Median": vals.median() if n else np.nan,
            "Max": vals.max() if n else np.nan,
            "CV %": (vals.std(ddof=1) / vals.mean() * 100) if n > 1 and vals.mean() != 0 else np.nan,
        })
    order = {p: i for i, p in enumerate(PARAMETERS)}
    return pd.DataFrame(rows).sort_values("Parameter", key=lambda s: s.map(order)).reset_index(drop=True)


@dataclass
class Relationship:
    x: str
    y: str
    n_pairs: int
    pearson: float | None
    spearman: float | None
    sufficient: bool
    message: str
    pairs: pd.DataFrame = field(default_factory=pd.DataFrame)


def _pearson(a: pd.Series, b: pd.Series) -> float | None:
    if a.std() == 0 or b.std() == 0:
        return None
    return float(np.corrcoef(a, b)[0, 1])


def sample_level_pairs(measurements: pd.DataFrame, x: str, y: str) -> pd.DataFrame:
    """Pair two parameters by sample (mean of each parameter per sample)."""
    d = measurements[measurements["parameter"].isin([x, y]) & measurements["canonical_value"].notna()]
    if d.empty:
        return pd.DataFrame(columns=["sample_id", "fluid_category", x, y])
    piv = d.pivot_table(index=["sample_id", "fluid_category"], columns="parameter",
                        values="canonical_value", aggfunc="mean").reset_index()
    if x not in piv or y not in piv:
        return pd.DataFrame(columns=["sample_id", "fluid_category", x, y])
    return piv[["sample_id", "fluid_category", x, y]].dropna()


def relationship(measurements: pd.DataFrame, x: str, y: str) -> Relationship:
    pairs = sample_level_pairs(measurements, x, y)
    n = len(pairs)
    if n < 3:
        return Relationship(x, y, n, None, None, False,
                            f"Only {n} sample(s) have usable values for both {x} and {y}; "
                            "no association can be estimated.", pairs)
    pr = _pearson(pairs[x], pairs[y])
    sr = _pearson(pairs[x].rank(), pairs[y].rank())
    if n < CORRELATION_MIN_PAIRS:
        msg = (f"{n} paired samples is below the minimum of {CORRELATION_MIN_PAIRS} FluidIQ uses "
               "before reporting a correlation coefficient. The scatter is shown for exploration only.")
        return Relationship(x, y, n, None, None, False, msg, pairs)
    if pr is None:
        msg = "One of the parameters has no variation in the selected data; correlation is undefined."
    else:
        strength = abs(sr if sr is not None else pr)
        word = "weak" if strength < 0.3 else "moderate" if strength < 0.7 else "strong"
        msg = (f"Across {n} samples, Pearson r = {pr:.2f} and Spearman ρ = {sr:.2f} "
               f"(a {word} association in this dataset). Correlation describes co-variation in "
               "the selected records only and does not indicate cause and effect.")
    return Relationship(x, y, n, pr, sr, True, msg, pairs)


# --------------------------------------------------------------------------
# Sample profile summary
# --------------------------------------------------------------------------

def sample_measurements_with_status(conn: sqlite3.Connection, sample_id: str) -> pd.DataFrame:
    meas = db.list_measurements(conn, sample_ids=[sample_id])
    limits = db.list_reference_limits(conn, active_only=True)
    return evaluate_frame(meas, limits)


def sample_observations(conn: sqlite3.Connection, sample_id: str) -> list[str]:
    """Automated, factual observations about a sample derived from stored records."""
    sample = db.get_sample(conn, sample_id)
    if sample is None:
        return []
    meas = sample_measurements_with_status(conn, sample_id)
    obs: list[str] = []
    if meas.empty:
        return ["No measurements have been recorded for this sample yet (awaiting analysis)."]
    usable = meas[meas["value"].notna()]
    dates = meas["measured_date"].dropna()
    span = ""
    if not dates.empty:
        d0, d1 = dates.min().date(), dates.max().date()
        span = f" between {d0} and {d1}" if d1 != d0 else f" on {d0}"
    obs.append(f"{len(meas)} measurement record(s) across {meas['parameter'].nunique()} parameter(s) "
               f"were recorded{span}; {len(usable)} have a usable numeric value.")
    n_missing = len(meas) - len(usable)
    if n_missing:
        params = ", ".join(sorted(meas.loc[meas["value"].isna(), "parameter"].unique()))
        obs.append(f"{n_missing} record(s) have no usable numeric value ({params}).")
    counts = meas["limit_status"].value_counts()
    for status, verb in ((ABOVE, "above"), (BELOW, "below")):
        sub = meas[meas["limit_status"] == status]
        if not sub.empty:
            items = "; ".join(
                f"{r.parameter} {format_value(r.parameter, r.value)} {r.unit} (configured range {r.limit_range}"
                f"{', synthetic demonstration limit' if r.limit_synthetic else ''})"
                for r in sub.itertuples(index=False)
            )
            obs.append(f"{len(sub)} value(s) {verb} the configured range: {items}.")
    if counts.get(WITHIN, 0):
        obs.append(f"{counts[WITHIN]} value(s) lie within their configured ranges.")
    if counts.get(NO_LIMIT, 0):
        params = ", ".join(sorted(meas.loc[meas["limit_status"] == NO_LIMIT, "parameter"].unique()))
        obs.append(f"No reference limit is configured for: {params}.")
    if counts.get(REVIEW, 0):
        obs.append(f"{counts[REVIEW]} value(s) could not be compared with a limit and require review.")
    flags = db.list_flags(conn, status="Open", sample_ids=[sample_id])
    if not flags.empty:
        kinds = flags["flag_type"].map(FLAG_TYPES).value_counts()
        obs.append(f"{flags['measurement_id'].nunique()} measurement(s) have open validation flags ("
                   + ", ".join(f"{k}: {v}" for k, v in kinds.items()) + ").")
    else:
        obs.append("There are no open validation flags for this sample.")
    reviewed = meas[meas["review_status"] != "Unreviewed"]["review_status"].value_counts()
    if not reviewed.empty:
        obs.append("Review decisions recorded: " + ", ".join(f"{k} {v}" for k, v in reviewed.items()) + ".")
    for param, grp in usable.groupby("parameter"):
        if len(grp) >= 3 and grp["measured_date"].notna().sum() >= 3:
            g = grp.sort_values("measured_date")
            first, last = g["canonical_value"].iloc[0], g["canonical_value"].iloc[-1]
            unit = PARAMETERS[param].canonical_unit
            obs.append(f"{param}: {len(g)} results recorded over time, first "
                       f"{format_value(param, first)} {unit} and most recent "
                       f"{format_value(param, last)} {unit}.")
    return obs
