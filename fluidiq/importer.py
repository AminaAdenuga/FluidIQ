"""CSV import for samples and measurements.

Import is a two-step process: ``prepare_*`` builds a preview that explains what
will happen to each row (nothing is written), then ``commit_*`` writes the
accepted rows. Uploaded values are stored verbatim in ``raw_value``; rows with
questionable values are imported and flagged by the validation engine rather
than silently altered or dropped.
"""
from __future__ import annotations

import csv
import io
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime

import pandas as pd

from . import database as db
from .config import FLUID_CATEGORIES, MAX_UPLOAD_BYTES, MAX_UPLOAD_ROWS, PARAMETERS
from .units import is_known_unit, normalise_parameter, normalise_unit, parse_numeric, to_canonical
from .validation import run_validation

MEASUREMENT_COLUMNS = ["sample_id", "parameter", "value", "unit", "measured_at", "method",
                       "analyst_id", "comments"]
MEASUREMENT_REQUIRED = ["sample_id", "parameter", "value", "unit"]

SAMPLE_COLUMNS = ["sample_id", "sample_name", "fluid_category", "sample_source",
                  "collection_location", "collection_date", "collection_time", "analysis_date",
                  "description", "analyst_id", "comments"]
SAMPLE_REQUIRED = ["sample_id", "sample_name", "fluid_category"]


class UploadError(db.FluidIQError):
    pass


@dataclass
class ImportPreview:
    rows: pd.DataFrame          # original columns + row_number, status, notes
    ready: int
    rejected: int
    warnings: int


def read_csv_upload(data: bytes, filename: str) -> pd.DataFrame:
    """Safely parse an uploaded CSV into a DataFrame of strings."""
    if not filename.lower().endswith(".csv"):
        raise UploadError("Only .csv files are accepted.")
    if len(data) == 0:
        raise UploadError("The uploaded file is empty.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise UploadError(f"File exceeds the {MAX_UPLOAD_BYTES // (1024 * 1024)} MB upload limit.")
    if b"\x00" in data[:4096]:
        raise UploadError("The file appears to be binary, not a text CSV file.")
    text = None
    for enc in ("utf-8-sig", "cp1252"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise UploadError("Could not decode the file. Save it as UTF-8 CSV and try again.")
    try:
        df = pd.read_csv(io.StringIO(text), dtype=str, keep_default_na=False,
                         skip_blank_lines=True, quoting=csv.QUOTE_MINIMAL)
    except (pd.errors.ParserError, pd.errors.EmptyDataError) as exc:
        raise UploadError(f"The CSV could not be parsed: {exc}") from exc
    if len(df) > MAX_UPLOAD_ROWS:
        raise UploadError(f"File has {len(df)} rows; the limit is {MAX_UPLOAD_ROWS}.")
    df.columns = [re.sub(r"\s+", "_", str(c).strip().lower()) for c in df.columns]
    df = df.apply(lambda c: c.str.strip())
    df = df[~(df == "").all(axis=1)].reset_index(drop=True)
    return df


def _check_columns(df: pd.DataFrame, required: list[str]) -> None:
    missing = [c for c in required if c not in df.columns]
    if missing:
        raise UploadError(f"Missing required column(s): {', '.join(missing)}. "
                          "Download the template to see the expected layout.")


def _valid_datetime(text: str) -> bool:
    if not text:
        return True
    try:
        datetime.fromisoformat(text.replace("T", " "))
        return True
    except ValueError:
        return False


# --------------------------------------------------------------------------
# Measurements
# --------------------------------------------------------------------------

def prepare_measurement_import(conn: sqlite3.Connection, df: pd.DataFrame) -> ImportPreview:
    _check_columns(df, MEASUREMENT_REQUIRED)
    df = df.copy()
    for c in MEASUREMENT_COLUMNS:
        if c not in df.columns:
            df[c] = ""
    known_samples = {r[0] for r in conn.execute("SELECT sample_id FROM samples")}
    existing = db.list_measurements(conn)
    existing_keys = set()
    for r in existing.itertuples(index=False):
        if pd.notna(r.canonical_value):
            existing_keys.add((r.sample_id, r.parameter, r.measured_at or "", round(r.canonical_value, 6)))

    statuses, notes, dup_db = [], [], []
    seen_in_file: dict[tuple, int] = {}
    for i, row in df.iterrows():
        issues: list[str] = []
        rejected = False
        sid = db.normalise_sample_id(row["sample_id"])
        param = normalise_parameter(row["parameter"])
        if not sid:
            issues.append("Sample ID is blank")
            rejected = True
        elif sid not in known_samples:
            issues.append(f"Sample '{sid}' is not registered")
            rejected = True
        if param is None:
            issues.append(f"Unknown parameter '{row['parameter']}'")
            rejected = True
        if not _valid_datetime(row["measured_at"]):
            issues.append(f"Invalid measured_at '{row['measured_at']}'")
            rejected = True
        is_dup_db = False
        if not rejected:
            value, vstatus = parse_numeric(row["value"])
            unit = normalise_unit(row["unit"])
            if vstatus == "missing":
                issues.append("Missing value (will be imported and flagged)")
            elif vstatus == "invalid":
                issues.append(f"Non-numeric value '{row['value']}' (will be imported and flagged)")
            if not unit:
                issues.append("Missing unit (will be flagged)")
            elif not is_known_unit(param, unit):
                issues.append(f"Unrecognised unit '{row['unit']}' for {param} (will be flagged)")
            cv = to_canonical(param, value, unit)
            if cv is not None:
                try:
                    when = db._clean_datetime(row["measured_at"]) or ""
                except db.InputError:
                    when = ""
                key = (sid, param, when, round(cv, 6))
                if key in existing_keys:
                    issues.append("Duplicates an existing database record")
                    is_dup_db = True
                if key in seen_in_file:
                    issues.append(f"Duplicates row {seen_in_file[key]} of this file")
                else:
                    seen_in_file[key] = i + 2  # +2: header row and 1-based numbering
        statuses.append("Rejected" if rejected else ("Warning" if issues else "Ready"))
        notes.append("; ".join(issues))
        dup_db.append(is_dup_db)
    out = df[MEASUREMENT_COLUMNS].copy()
    out.insert(0, "row_number", range(2, len(df) + 2))
    out["status"] = statuses
    out["notes"] = notes
    out["duplicate_of_existing"] = dup_db
    return ImportPreview(out, ready=int((out["status"] != "Rejected").sum()),
                         rejected=int((out["status"] == "Rejected").sum()),
                         warnings=int((out["status"] == "Warning").sum()))


def commit_measurement_import(
    conn: sqlite3.Connection,
    preview: ImportPreview,
    filename: str,
    skip_existing_duplicates: bool = False,
    performed_by: str | None = None,
    is_demo: bool = False,
) -> dict[str, object]:
    rows = preview.rows[preview.rows["status"] != "Rejected"]
    if skip_existing_duplicates:
        rows = rows[~rows["duplicate_of_existing"]]
    batch = f"CSV-{datetime.now():%Y%m%d%H%M%S}-{re.sub(r'[^A-Za-z0-9_.-]', '_', filename)[:40]}"
    with db.transaction(conn):
        for r in rows.itertuples(index=False):
            db.add_measurement(
                conn, r.sample_id, r.parameter, r.value or None, r.unit or None,
                r.measured_at or None, r.method or None, r.analyst_id or performed_by or None,
                r.comments or None, source="demo" if is_demo else "csv", import_batch=batch,
                is_demo=is_demo, commit=False,
            )
        db.log_audit(conn, "system", batch, "IMPORT_MEASUREMENTS",
                     revised_value=f"{len(rows)} measurements imported",
                     reason=f"CSV import of '{filename}' ({preview.rejected} rows rejected)",
                     performed_by=performed_by)
    summary = run_validation(conn)
    return {"imported": len(rows), "rejected": preview.rejected, "batch": batch,
            "open_flags": summary["open"]}


# --------------------------------------------------------------------------
# Samples
# --------------------------------------------------------------------------

def prepare_sample_import(conn: sqlite3.Connection, df: pd.DataFrame) -> ImportPreview:
    _check_columns(df, SAMPLE_REQUIRED)
    df = df.copy()
    for c in SAMPLE_COLUMNS:
        if c not in df.columns:
            df[c] = ""
    known = {r[0] for r in conn.execute("SELECT sample_id FROM samples")}
    seen: dict[str, int] = {}
    statuses, notes = [], []
    for i, row in df.iterrows():
        issues: list[str] = []
        rejected = False
        sid = db.normalise_sample_id(row["sample_id"])
        if not sid or not re.fullmatch(r"^[A-Za-z0-9][A-Za-z0-9_\-./]{1,39}$", sid):
            issues.append(f"Invalid sample ID '{row['sample_id']}'")
            rejected = True
        elif sid in known:
            issues.append(f"Sample ID '{sid}' is already registered")
            rejected = True
        elif sid in seen:
            issues.append(f"Sample ID repeated (first on row {seen[sid]})")
            rejected = True
        else:
            seen[sid] = i + 2
        if not row["sample_name"]:
            issues.append("Sample name is blank")
            rejected = True
        if row["fluid_category"] not in FLUID_CATEGORIES:
            issues.append(f"Unknown fluid category '{row['fluid_category']}'")
            rejected = True
        for f in ("collection_date", "analysis_date"):
            if row[f] and not _valid_datetime(row[f]):
                issues.append(f"Invalid {f} '{row[f]}'")
                rejected = True
        if row["collection_time"] and not re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d(:[0-5]\d)?",
                                                       row["collection_time"]):
            issues.append(f"Invalid collection_time '{row['collection_time']}'")
            rejected = True
        if not rejected:
            missing = [f for f in ("sample_source", "collection_location", "collection_date",
                                   "analyst_id") if not row[f]]
            if missing:
                issues.append(f"Incomplete: {', '.join(missing)} blank")
        statuses.append("Rejected" if rejected else ("Warning" if issues else "Ready"))
        notes.append("; ".join(issues))
    out = df[SAMPLE_COLUMNS].copy()
    out.insert(0, "row_number", range(2, len(df) + 2))
    out["status"] = statuses
    out["notes"] = notes
    return ImportPreview(out, ready=int((out["status"] != "Rejected").sum()),
                         rejected=int((out["status"] == "Rejected").sum()),
                         warnings=int((out["status"] == "Warning").sum()))


def commit_sample_import(
    conn: sqlite3.Connection, preview: ImportPreview, filename: str, performed_by: str | None = None
) -> dict[str, object]:
    rows = preview.rows[preview.rows["status"] != "Rejected"]
    with db.transaction(conn):
        for r in rows.to_dict("records"):
            data = {k: (v or None) for k, v in r.items() if k in SAMPLE_COLUMNS}
            db.create_sample(conn, data, performed_by=performed_by, commit=False)
        db.log_audit(conn, "system", None, "IMPORT_SAMPLES",
                     revised_value=f"{len(rows)} samples imported",
                     reason=f"CSV import of '{filename}' ({preview.rejected} rows rejected)",
                     performed_by=performed_by)
    return {"imported": len(rows), "rejected": preview.rejected}


# --------------------------------------------------------------------------
# Templates and exports
# --------------------------------------------------------------------------

def measurement_template() -> pd.DataFrame:
    return pd.DataFrame([
        {"sample_id": "SAMPLE-001", "parameter": "pH", "value": "7.85", "unit": "pH units",
         "measured_at": "2026-01-15 09:30", "method": "pH meter", "analyst_id": "AN01",
         "comments": "Example row - replace with your own data"},
        {"sample_id": "SAMPLE-001", "parameter": "Conductivity", "value": "1450", "unit": "µS/cm",
         "measured_at": "2026-01-15 09:45", "method": "Conductivity probe", "analyst_id": "AN01",
         "comments": ""},
    ], columns=MEASUREMENT_COLUMNS)


def sample_template() -> pd.DataFrame:
    return pd.DataFrame([
        {"sample_id": "SAMPLE-001", "sample_name": "Example cooling tower basin", "fluid_category":
         "Cooling Water", "sample_source": "Cooling tower basin", "collection_location": "Unit A",
         "collection_date": "2026-01-15", "collection_time": "08:45", "analysis_date": "2026-01-15",
         "description": "Example row - replace with your own data", "analyst_id": "AN01",
         "comments": ""},
    ], columns=SAMPLE_COLUMNS)


def units_reference() -> pd.DataFrame:
    return pd.DataFrame([
        {"parameter": p, "standard_unit": s.canonical_unit,
         "accepted_units": ", ".join(s.units)} for p, s in PARAMETERS.items()
    ])


_FORMULA_PREFIX = ("=", "+", "-", "@", "\t", "\r")


def to_safe_csv(df: pd.DataFrame) -> bytes:
    """CSV bytes with spreadsheet formula injection neutralised in text cells."""
    out = df.copy()
    for c in out.columns:
        if out[c].dtype == object or pd.api.types.is_string_dtype(out[c]):
            out[c] = out[c].map(
                lambda v: ("'" + v) if isinstance(v, str) and v.startswith(_FORMULA_PREFIX)
                and parse_numeric(v)[1] != "ok" else v
            )
    return out.to_csv(index=False).encode("utf-8-sig")
