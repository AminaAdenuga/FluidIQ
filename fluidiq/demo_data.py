"""Synthetic demonstration dataset.

SYNTHETIC DEMONSTRATION DATA — NOT REAL INDUSTRIAL OR LABORATORY RESULTS.

Values are generated from a seeded random-number generator around plausible,
textbook-order-of-magnitude levels. Site names are generic placeholders and do
not refer to any real facility, company or laboratory. Every record is stored
with ``is_demo = 1`` and sample IDs start with ``DEMO-`` so demonstration data
stays separate from user data and can be removed without touching it.

Deliberate data-quality issues are injected so the validation engine has
something to find: missing values, non-numeric entries, duplicates, a
conflicting replicate, non-standard and unrecognised units, physically
implausible values, statistical outliers and values outside the synthetic limits.
"""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta

import numpy as np

from . import database as db
from .config import APPLICABLE_PARAMETERS, DEMO_PREFIX, SYNTHETIC_LABEL
from .validation import run_validation

SEED = 20260601
START = date(2026, 6, 1)
SYNTHETIC_SOURCE = "SYNTHETIC DEMONSTRATION LIMIT — not a regulatory, contractual or certified value"

# (mean, sd) in canonical units
PROFILES: dict[str, dict[str, tuple[float, float]]] = {
    "Drilling Fluid": {"pH": (9.6, 0.35), "Density": (1230, 70), "Viscosity": (36, 6),
                       "Chloride": (31000, 6000), "Temperature": (44, 5), "Conductivity": (62000, 9000)},
    "Produced Water": {"pH": (6.8, 0.3), "Density": (1062, 14), "Conductivity": (118000, 15000),
                       "Turbidity": (55, 18), "Chloride": (56000, 9000), "Temperature": (41, 5),
                       "Total Dissolved Solids": (96000, 14000)},
    "Process Water": {"pH": (7.4, 0.2), "Conductivity": (450, 70), "Turbidity": (1.4, 0.4),
                      "Chloride": (42, 8), "Temperature": (24, 2), "Total Dissolved Solids": (285, 45)},
    "Cooling Water": {"pH": (8.1, 0.2), "Conductivity": (2200, 300), "Turbidity": (5.5, 1.6),
                      "Chloride": (240, 40), "Temperature": (31, 2.5), "Total Dissolved Solids": (1480, 200)},
    "Industrial Wastewater": {"pH": (7.3, 0.5), "Conductivity": (3400, 600), "Turbidity": (42, 12),
                              "Chloride": (580, 110), "Temperature": (28, 3),
                              "Total Dissolved Solids": (2350, 400)},
}

UNITS = {"pH": "pH units", "Density": "kg/m³", "Viscosity": "mPa·s", "Conductivity": "µS/cm",
         "Turbidity": "NTU", "Chloride": "mg/L", "Temperature": "°C", "Total Dissolved Solids": "mg/L"}

DECIMALS = {"pH": 2, "Density": 0, "Viscosity": 1, "Conductivity": 0, "Turbidity": 1,
            "Chloride": 0, "Temperature": 1, "Total Dissolved Solids": 0}

# Monitoring points: (code, category, source, location, n_samples, interval_days)
POINTS = [
    ("DF", "Drilling Fluid", "Active mud system (synthetic)", "Demo Rig Site A — pit 1", 5, 21),
    ("DF", "Drilling Fluid", "Reserve mud tank (synthetic)", "Demo Rig Site A — reserve tank", 3, 35),
    ("PW", "Produced Water", "Separator water outlet (synthetic)", "Demo Production Facility B", 5, 21),
    ("PW", "Produced Water", "Skim tank outlet (synthetic)", "Demo Production Facility B", 3, 35),
    ("PR", "Process Water", "Boiler feed water (synthetic)", "Demo Process Plant C", 5, 21),
    ("CW", "Cooling Water", "Cooling tower basin (synthetic)", "Demo Process Plant C — CT-1", 6, 18),
    ("WW", "Industrial Wastewater", "Effluent equalisation tank (synthetic)", "Demo Treatment Unit D", 5, 21),
]

DEMO_LIMITS = [
    ("Drilling Fluid", "pH", 9.0, 10.5), ("Drilling Fluid", "Density", 1100, 1400),
    ("Drilling Fluid", "Viscosity", 25, 50), ("Drilling Fluid", "Chloride", None, 45000),
    ("Produced Water", "pH", 6.0, 8.5), ("Produced Water", "Turbidity", None, 90),
    ("Produced Water", "Total Dissolved Solids", None, 120000),
    ("Process Water", "pH", 6.8, 8.0), ("Process Water", "Conductivity", None, 600),
    ("Process Water", "Turbidity", None, 2.5), ("Process Water", "Chloride", None, 60),
    ("Cooling Water", "pH", 7.5, 8.8), ("Cooling Water", "Conductivity", None, 2800),
    ("Cooling Water", "Chloride", None, 350), ("Cooling Water", "Turbidity", None, 10),
    ("Industrial Wastewater", "pH", 6.0, 9.0), ("Industrial Wastewater", "Turbidity", None, 70),
    ("Industrial Wastewater", "Temperature", None, 35),
    ("Industrial Wastewater", "Total Dissolved Solids", None, 3500),
]

ANALYSTS = ["AN-01", "AN-02", "AN-03"]


def _fmt(param: str, v: float) -> str:
    d = DECIMALS[param]
    return f"{v:.{d}f}"


def load_demo_data(conn: sqlite3.Connection, performed_by: str | None = None) -> dict[str, int]:
    """Insert the demonstration dataset. Refuses to run if demo data is already present."""
    if db.demo_data_present(conn):
        raise db.FluidIQError("Demonstration data is already loaded. Remove it first to reload.")
    rng = np.random.default_rng(SEED)
    counts = {"samples": 0, "measurements": 0, "limits": 0}
    seq: dict[str, int] = {}
    sample_params: dict[str, list[tuple[str, int]]] = {}  # sample_id -> [(param, measurement_id)]

    with db.transaction(conn):
        for code, cat, source, location, n, interval in POINTS:
            for k in range(n):
                seq[code] = seq.get(code, 0) + 1
                sid = f"{DEMO_PREFIX}{code}-{seq[code]:03d}"
                offset = int(rng.integers(0, 6))
                cdate = START + timedelta(days=k * interval + offset + (0 if code != "DF" else 2))
                adate = cdate + timedelta(days=int(rng.integers(0, 3)))
                awaiting = k == n - 1 and code in ("CW", "WW")
                ctime = f"{int(rng.integers(7, 16)):02d}:{int(rng.choice([0, 15, 30, 45])):02d}"
                db.create_sample(conn, {
                    "sample_id": sid,
                    "sample_name": f"{source.replace(' (synthetic)', '')} — {cdate:%d %b %Y}",
                    "fluid_category": cat, "sample_source": source, "collection_location": location,
                    "collection_date": cdate, "collection_time": ctime,
                    "analysis_date": None if awaiting else adate,
                    "description": f"{SYNTHETIC_LABEL} Routine monitoring sample (illustrative).",
                    "analyst_id": ANALYSTS[int(rng.integers(0, 3))], "comments": None,
                }, is_demo=True, performed_by=performed_by or "demo-loader", commit=False)
                counts["samples"] += 1
                sample_params[sid] = []
                # Last sample at each point is awaiting analysis (no measurements yet)
                if awaiting:
                    continue
                prof = PROFILES[cat]
                trend = 1 + 0.03 * k if code in ("CW", "WW") else 1.0  # gentle concentration drift
                for param in APPLICABLE_PARAMETERS[cat]:
                    mean, sd = prof[param]
                    scale = trend if param in ("Conductivity", "Chloride", "Total Dissolved Solids") else 1
                    v = max(rng.normal(mean * scale, sd), 0.05 * mean)
                    hh = 8 + int(rng.integers(0, 8))
                    mid = db.add_measurement(
                        conn, sid, param, _fmt(param, v), UNITS[param],
                        f"{adate.isoformat()} {hh:02d}:{int(rng.choice([0, 20, 40])):02d}",
                        method="Illustrative bench method", analyst_id=ANALYSTS[int(rng.integers(0, 3))],
                        source="demo", is_demo=True, commit=False,
                    )
                    sample_params[sid].append((param, mid))
                    counts["measurements"] += 1

        counts["measurements"] += _inject_issues(conn, sample_params)

        # Incomplete metadata on one sample
        conn.execute(f"UPDATE samples SET collection_location = NULL, analyst_id = NULL "
                     f"WHERE sample_id = '{DEMO_PREFIX}PW-008'")

        for cat, param, lo, hi in DEMO_LIMITS:
            db.add_reference_limit(conn, {
                "fluid_category": cat, "parameter": param, "lower_limit": lo, "upper_limit": hi,
                "unit": UNITS[param], "reference_source": SYNTHETIC_SOURCE,
                "specification": "FluidIQ demonstration specification DS-01 (synthetic)",
                "effective_date": "2026-01-01", "is_synthetic": True,
                "notes": "Created for demonstration only.",
            }, is_demo=True, performed_by="demo-loader", commit=False)
            counts["limits"] += 1
        db.log_audit(conn, "system", None, "LOAD_DEMO_DATA",
                     revised_value=f"{counts['samples']} samples, {counts['measurements']} measurements, "
                                   f"{counts['limits']} limits",
                     reason=SYNTHETIC_LABEL, performed_by=performed_by)
    run_validation(conn)
    return counts


def _mid(sample_params: dict, sid: str, param: str) -> int | None:
    for p, mid in sample_params.get(sid, []):
        if p == param:
            return mid
    return None


def _overwrite_demo(conn: sqlite3.Connection, mid: int | None, raw: str | None, unit: str | None = None) -> None:
    """Set a demo measurement's *as-generated* entry (before any user sees it; not a correction)."""
    if mid is None:
        return
    from .units import parse_numeric
    value, _ = parse_numeric(raw)
    if unit is None:
        conn.execute("UPDATE measurements SET raw_value = ?, value = ? WHERE measurement_id = ?",
                     (raw, value, mid))
    else:
        conn.execute("UPDATE measurements SET raw_value = ?, value = ?, unit = ?, raw_unit = ? "
                     "WHERE measurement_id = ?", (raw, value, unit, unit, mid))


def _duplicate(conn: sqlite3.Connection, mid: int, raw: str | None = None) -> None:
    row = db.get_measurement(conn, mid)
    db.add_measurement(conn, row["sample_id"], row["parameter"], raw if raw is not None else row["raw_value"],
                       row["unit"], row["measured_at"], row["method"], row["analyst_id"],
                       "Second entry of the same result (synthetic data-entry duplicate)" if raw is None
                       else "Replicate entry with a different value (synthetic)",
                       source="demo", is_demo=True, commit=False)


def _inject_issues(conn: sqlite3.Connection, sp: dict) -> int:
    """Introduce known data-quality issues. Returns number of extra measurements added."""
    P = DEMO_PREFIX
    # Missing values
    _overwrite_demo(conn, _mid(sp, f"{P}PW-002", "Turbidity"), None)
    _overwrite_demo(conn, _mid(sp, f"{P}PR-003", "Chloride"), None)
    _overwrite_demo(conn, _mid(sp, f"{P}DF-004", "Viscosity"), None)
    # Invalid numeric entries
    _overwrite_demo(conn, _mid(sp, f"{P}PR-002", "Turbidity"), "<0.5")
    _overwrite_demo(conn, _mid(sp, f"{P}WW-002", "Chloride"), "N/A")
    _overwrite_demo(conn, _mid(sp, f"{P}CW-003", "pH"), "8..1")
    # Physically implausible values
    _overwrite_demo(conn, _mid(sp, f"{P}WW-003", "pH"), "15.2")
    _overwrite_demo(conn, _mid(sp, f"{P}PW-005", "Turbidity"), "-3.0")
    # Statistical outliers (plausible but unusual)
    _overwrite_demo(conn, _mid(sp, f"{P}PW-006", "Temperature"), "79.5")
    _overwrite_demo(conn, _mid(sp, f"{P}DF-006", "Conductivity"), "158000")
    # Outside synthetic limits
    _overwrite_demo(conn, _mid(sp, f"{P}CW-004", "Chloride"), "1180")
    _overwrite_demo(conn, _mid(sp, f"{P}PR-004", "Conductivity"), "960")
    # Outside synthetic limits
    _overwrite_demo(conn, _mid(sp, f"{P}DF-002", "Density"), "1460")
    _overwrite_demo(conn, _mid(sp, f"{P}PW-003", "pH"), "5.62")
    _overwrite_demo(conn, _mid(sp, f"{P}WW-004", "Temperature"), "38.4")
    # Unit issues: valid alternative units and an unrecognised one
    _overwrite_demo(conn, _mid(sp, f"{P}DF-005", "Density"), "1.24", "g/cm³")
    _overwrite_demo(conn, _mid(sp, f"{P}PW-004", "Conductivity"), "121.5", "mS/cm")
    _overwrite_demo(conn, _mid(sp, f"{P}PR-005", "Chloride"), "44", "ppm")
    # Duplicates and a conflicting replicate
    added = 0
    for sid, param in ((f"{P}DF-001", "pH"), (f"{P}PW-001", "Chloride"), (f"{P}CW-002", "Conductivity")):
        mid = _mid(sp, sid, param)
        if mid:
            _duplicate(conn, mid)
            added += 1
    mid = _mid(sp, f"{P}PR-001", "pH")
    if mid:
        _duplicate(conn, mid, raw="7.92")
        added += 1
    return added
