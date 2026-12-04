"""SQLite persistence layer for FluidIQ.

Design notes
------------
* ``samples.sample_id`` is the user-facing primary key (case-insensitive) so
  duplicate identifiers are rejected by the database itself.
* ``measurements.raw_value`` stores the entry exactly as typed or uploaded and is
  never modified. ``measurements.value`` is the working numeric value; it only
  changes through an audited edit or correction.
* ``audit_log`` is append-only: triggers abort any UPDATE or DELETE.
* Every write that changes an existing record writes an audit entry in the same
  transaction.
"""
from __future__ import annotations

import logging
import re
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable, Iterator

import pandas as pd

from .config import (
    EXCLUSION_SCOPES,
    FLUID_CATEGORIES,
    PARAMETERS,
    REVIEW_STATUSES,
    SAMPLE_ID_PATTERN,
    SAMPLE_REQUIRED_FIELDS,
    get_db_path,
)
from .units import is_known_unit, normalise_parameter, normalise_unit, parse_numeric, to_canonical

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1


class FluidIQError(Exception):
    """Base class for expected, user-facing errors."""


class DuplicateSampleError(FluidIQError):
    pass


class RecordNotFoundError(FluidIQError):
    pass


class InputError(FluidIQError):
    pass


def now_ts() -> str:
    return datetime.now().isoformat(sep=" ", timespec="seconds")


def _sql_list(values: Iterable[str]) -> str:
    return ", ".join("'" + v.replace("'", "''") + "'" for v in values)


SCHEMA = f"""
CREATE TABLE IF NOT EXISTS app_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS samples (
    sample_id           TEXT PRIMARY KEY COLLATE NOCASE,
    sample_name         TEXT NOT NULL CHECK (length(trim(sample_name)) > 0),
    fluid_category      TEXT NOT NULL CHECK (fluid_category IN ({_sql_list(FLUID_CATEGORIES)})),
    sample_source       TEXT,
    collection_location TEXT,
    collection_date     TEXT,
    collection_time     TEXT,
    analysis_date       TEXT,
    description         TEXT,
    analyst_id          TEXT,
    comments            TEXT,
    is_demo             INTEGER NOT NULL DEFAULT 0 CHECK (is_demo IN (0, 1)),
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS measurements (
    measurement_id  INTEGER PRIMARY KEY AUTOINCREMENT,
    sample_id       TEXT NOT NULL COLLATE NOCASE
                    REFERENCES samples(sample_id) ON UPDATE CASCADE ON DELETE RESTRICT,
    parameter       TEXT NOT NULL CHECK (parameter IN ({_sql_list(PARAMETERS)})),
    raw_value       TEXT,
    value           REAL,
    unit            TEXT,
    raw_unit        TEXT,
    measured_at     TEXT,
    method          TEXT,
    analyst_id      TEXT,
    comments        TEXT,
    source          TEXT NOT NULL CHECK (source IN ('manual', 'csv', 'demo')),
    import_batch    TEXT,
    review_status   TEXT NOT NULL DEFAULT 'Unreviewed'
                    CHECK (review_status IN ({_sql_list(REVIEW_STATUSES)})),
    review_note     TEXT,
    excluded_scope  TEXT CHECK (excluded_scope IS NULL OR excluded_scope IN ({_sql_list(EXCLUSION_SCOPES)})),
    is_demo         INTEGER NOT NULL DEFAULT 0 CHECK (is_demo IN (0, 1)),
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_measurements_sample ON measurements(sample_id, parameter);
CREATE INDEX IF NOT EXISTS idx_measurements_date ON measurements(measured_at);

CREATE TABLE IF NOT EXISTS reference_limits (
    limit_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    fluid_category    TEXT NOT NULL CHECK (fluid_category IN ({_sql_list(FLUID_CATEGORIES)})),
    parameter         TEXT NOT NULL CHECK (parameter IN ({_sql_list(PARAMETERS)})),
    lower_limit       REAL,
    upper_limit       REAL,
    unit              TEXT NOT NULL,
    reference_source  TEXT NOT NULL CHECK (length(trim(reference_source)) > 0),
    specification     TEXT,
    effective_date    TEXT NOT NULL,
    is_synthetic      INTEGER NOT NULL DEFAULT 0 CHECK (is_synthetic IN (0, 1)),
    is_demo           INTEGER NOT NULL DEFAULT 0 CHECK (is_demo IN (0, 1)),
    active            INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    notes             TEXT,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL,
    CHECK (lower_limit IS NOT NULL OR upper_limit IS NOT NULL),
    CHECK (lower_limit IS NULL OR upper_limit IS NULL OR lower_limit <= upper_limit)
);

CREATE TABLE IF NOT EXISTS validation_flags (
    flag_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    measurement_id  INTEGER NOT NULL
                    REFERENCES measurements(measurement_id) ON DELETE CASCADE,
    flag_type       TEXT NOT NULL,
    severity        TEXT NOT NULL CHECK (severity IN ('High', 'Medium', 'Low')),
    reason          TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'Open' CHECK (status IN ('Open', 'Resolved', 'Cleared')),
    superseded      INTEGER NOT NULL DEFAULT 0 CHECK (superseded IN (0, 1)),
    resolution      TEXT,
    detected_at     TEXT NOT NULL,
    resolved_at     TEXT
);
CREATE INDEX IF NOT EXISTS idx_flags_measurement ON validation_flags(measurement_id, flag_type);

CREATE TABLE IF NOT EXISTS audit_log (
    audit_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp       TEXT NOT NULL,
    entity_type     TEXT NOT NULL CHECK (entity_type IN
                    ('sample', 'measurement', 'reference_limit', 'validation_flag', 'system')),
    entity_id       TEXT,
    action          TEXT NOT NULL,
    field_name      TEXT,
    original_value  TEXT,
    revised_value   TEXT,
    reason          TEXT,
    performed_by    TEXT
);
CREATE INDEX IF NOT EXISTS idx_audit_entity ON audit_log(entity_type, entity_id);

CREATE TRIGGER IF NOT EXISTS audit_log_no_update BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;

CREATE TRIGGER IF NOT EXISTS audit_log_no_delete BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
"""


# --------------------------------------------------------------------------
# Connection management
# --------------------------------------------------------------------------

def get_connection(db_path: str | Path | None = None) -> sqlite3.Connection:
    path = Path(db_path) if db_path else get_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    init_db(conn)
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.execute(
        "INSERT OR IGNORE INTO app_meta(key, value) VALUES ('schema_version', ?)",
        (str(SCHEMA_VERSION),),
    )
    conn.commit()


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Commit on success, roll back on any exception."""
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise


# --------------------------------------------------------------------------
# Audit log
# --------------------------------------------------------------------------

def log_audit(
    conn: sqlite3.Connection,
    entity_type: str,
    entity_id: Any,
    action: str,
    field_name: str | None = None,
    original_value: Any = None,
    revised_value: Any = None,
    reason: str | None = None,
    performed_by: str | None = None,
) -> None:
    conn.execute(
        """INSERT INTO audit_log(timestamp, entity_type, entity_id, action, field_name,
                                 original_value, revised_value, reason, performed_by)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            now_ts(), entity_type, None if entity_id is None else str(entity_id), action,
            field_name,
            None if original_value is None else str(original_value),
            None if revised_value is None else str(revised_value),
            reason, performed_by,
        ),
    )


def list_audit(
    conn: sqlite3.Connection,
    entity_type: str | None = None,
    entity_ids: Iterable[str] | None = None,
    limit: int | None = None,
) -> pd.DataFrame:
    sql = "SELECT * FROM audit_log WHERE 1=1"
    params: list[Any] = []
    if entity_type:
        sql += " AND entity_type = ?"
        params.append(entity_type)
    if entity_ids is not None:
        ids = [str(i) for i in entity_ids]
        if not ids:
            return pd.read_sql_query("SELECT * FROM audit_log WHERE 0", conn)
        sql += f" AND entity_id IN ({','.join('?' * len(ids))})"
        params.extend(ids)
    sql += " ORDER BY audit_id DESC"
    if limit:
        sql += f" LIMIT {int(limit)}"
    return pd.read_sql_query(sql, conn, params=params)


# --------------------------------------------------------------------------
# Samples
# --------------------------------------------------------------------------

SAMPLE_FIELDS = [
    "sample_name", "fluid_category", "sample_source", "collection_location",
    "collection_date", "collection_time", "analysis_date", "description",
    "analyst_id", "comments",
]


def normalise_sample_id(sample_id: str | None) -> str:
    return (sample_id or "").strip().upper()


def _clean_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, float) and pd.isna(value):
        return None
    text = str(value).strip()
    return text or None


def _clean_date(value: Any, field: str) -> str | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text).date().isoformat()
    except ValueError as exc:
        raise InputError(f"{field}: '{text}' is not a valid date (expected YYYY-MM-DD).") from exc


def _clean_time(value: Any) -> str | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    if hasattr(value, "strftime"):
        return value.strftime("%H:%M")
    text = str(value).strip()
    if not text:
        return None
    if not re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d(:[0-5]\d)?", text):
        raise InputError(f"collection_time: '{text}' is not a valid time (expected HH:MM).")
    return text[:5].zfill(5)


def _prepare_sample(data: dict[str, Any]) -> dict[str, Any]:
    clean: dict[str, Any] = {}
    for f in SAMPLE_FIELDS:
        if f not in data:
            continue
        if f in ("collection_date", "analysis_date"):
            clean[f] = _clean_date(data[f], f)
        elif f == "collection_time":
            clean[f] = _clean_time(data[f])
        else:
            clean[f] = _clean_text(data[f])
    if "fluid_category" in clean and clean["fluid_category"] not in FLUID_CATEGORIES:
        raise InputError(
            f"Fluid category '{clean['fluid_category']}' is not supported. "
            f"Choose one of: {', '.join(FLUID_CATEGORIES)}."
        )
    if "sample_name" in clean and not clean["sample_name"]:
        raise InputError("Sample name is required.")
    cd, ad = clean.get("collection_date"), clean.get("analysis_date")
    if cd and ad and ad < cd:
        raise InputError("Analysis date cannot be earlier than collection date.")
    return clean


def sample_exists(conn: sqlite3.Connection, sample_id: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM samples WHERE sample_id = ?", (normalise_sample_id(sample_id),)
    ).fetchone()
    return row is not None


def create_sample(
    conn: sqlite3.Connection,
    data: dict[str, Any],
    is_demo: bool = False,
    performed_by: str | None = None,
    commit: bool = True,
) -> str:
    """Register a sample. Raises DuplicateSampleError or InputError."""
    sample_id = normalise_sample_id(data.get("sample_id"))
    if not sample_id:
        raise InputError("Sample ID is required.")
    if not re.fullmatch(SAMPLE_ID_PATTERN, sample_id):
        raise InputError(
            "Sample ID must be 2–40 characters using letters, digits, '-', '_', '.' or '/'."
        )
    if sample_exists(conn, sample_id):
        raise DuplicateSampleError(f"Sample ID '{sample_id}' is already registered.")
    clean = _prepare_sample(data)
    if not clean.get("sample_name"):
        raise InputError("Sample name is required.")
    if not clean.get("fluid_category"):
        raise InputError("Fluid category is required.")
    ts = now_ts()
    cols = ["sample_id", *SAMPLE_FIELDS, "is_demo", "created_at", "updated_at"]
    values = [sample_id, *[clean.get(f) for f in SAMPLE_FIELDS], int(is_demo), ts, ts]
    try:
        conn.execute(
            f"INSERT INTO samples({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", values
        )
    except sqlite3.IntegrityError as exc:
        conn.rollback()
        if "UNIQUE" in str(exc) or "PRIMARY KEY" in str(exc):
            raise DuplicateSampleError(f"Sample ID '{sample_id}' is already registered.") from exc
        raise InputError(f"Sample could not be saved: {exc}") from exc
    log_audit(conn, "sample", sample_id, "CREATE", reason="Sample registered",
              performed_by=performed_by or clean.get("analyst_id"))
    if commit:
        conn.commit()
    log.info("Registered sample %s", sample_id)
    return sample_id


def get_sample(conn: sqlite3.Connection, sample_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM samples WHERE sample_id = ?", (normalise_sample_id(sample_id),)
    ).fetchone()
    return dict(row) if row else None


def list_samples(
    conn: sqlite3.Connection,
    search: str | None = None,
    categories: Iterable[str] | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    data_origin: str = "all",
) -> pd.DataFrame:
    """List samples with measurement counts. data_origin: 'all', 'user' or 'demo'."""
    sql = """
        SELECT s.*,
               (SELECT COUNT(*) FROM measurements m WHERE m.sample_id = s.sample_id) AS n_measurements,
               (SELECT COUNT(*) FROM validation_flags f JOIN measurements m
                    ON m.measurement_id = f.measurement_id
                 WHERE m.sample_id = s.sample_id AND f.status = 'Open') AS open_flags
        FROM samples s WHERE 1=1"""
    params: list[Any] = []
    if search:
        like = f"%{search.strip()}%"
        sql += (" AND (s.sample_id LIKE ? OR s.sample_name LIKE ? OR s.sample_source LIKE ?"
                " OR s.collection_location LIKE ? OR s.analyst_id LIKE ? OR s.description LIKE ?)")
        params.extend([like] * 6)
    cats = list(categories) if categories else []
    if cats:
        sql += f" AND s.fluid_category IN ({','.join('?' * len(cats))})"
        params.extend(cats)
    # Samples without a collection date are dated by their registration date so
    # that a date filter never silently hides them.
    sample_date = "COALESCE(s.collection_date, substr(s.created_at, 1, 10))"
    if date_from:
        sql += f" AND {sample_date} >= ?"
        params.append(date_from.isoformat())
    if date_to:
        sql += f" AND {sample_date} <= ?"
        params.append(date_to.isoformat())
    if data_origin == "user":
        sql += " AND s.is_demo = 0"
    elif data_origin == "demo":
        sql += " AND s.is_demo = 1"
    sql += " ORDER BY s.collection_date DESC, s.sample_id"
    return pd.read_sql_query(sql, conn, params=params)


def update_sample(
    conn: sqlite3.Connection,
    sample_id: str,
    changes: dict[str, Any],
    reason: str,
    performed_by: str | None = None,
) -> list[str]:
    """Update sample fields; each changed field is audited. Returns changed field names."""
    current = get_sample(conn, sample_id)
    if current is None:
        raise RecordNotFoundError(f"Sample '{sample_id}' was not found.")
    if not (reason or "").strip():
        raise InputError("A reason is required when editing a sample record.")
    clean = _prepare_sample({**{f: current[f] for f in SAMPLE_FIELDS}, **changes})
    changed = [f for f in SAMPLE_FIELDS if f in changes and clean.get(f) != current.get(f)]
    if not changed:
        return []
    with transaction(conn):
        sets = ", ".join(f"{f} = ?" for f in changed)
        conn.execute(
            f"UPDATE samples SET {sets}, updated_at = ? WHERE sample_id = ?",
            [clean[f] for f in changed] + [now_ts(), current["sample_id"]],
        )
        for f in changed:
            log_audit(conn, "sample", current["sample_id"], "UPDATE", f, current.get(f),
                      clean.get(f), reason, performed_by)
    return changed


def incomplete_samples(conn: sqlite3.Connection) -> pd.DataFrame:
    """Samples missing one or more required descriptive fields."""
    df = list_samples(conn)
    if df.empty:
        return df.assign(missing_fields=[])
    missing = df[SAMPLE_REQUIRED_FIELDS].isna() | (df[SAMPLE_REQUIRED_FIELDS].astype(str).apply(
        lambda c: c.str.strip()) == "")
    df["missing_fields"] = missing.apply(
        lambda r: ", ".join(c for c, v in r.items() if v), axis=1)
    return df[df["missing_fields"] != ""]


# --------------------------------------------------------------------------
# Measurements
# --------------------------------------------------------------------------

def _clean_datetime(value: Any) -> str | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    if isinstance(value, datetime):
        return value.isoformat(sep=" ", timespec="minutes")
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("T", " "))
    except ValueError as exc:
        raise InputError(
            f"measured_at: '{text}' is not a valid date/time (expected YYYY-MM-DD or "
            "YYYY-MM-DD HH:MM)."
        ) from exc
    if len(text) <= 10:
        return parsed.date().isoformat()
    return parsed.isoformat(sep=" ", timespec="minutes")


def add_measurement(
    conn: sqlite3.Connection,
    sample_id: str,
    parameter: str,
    raw_value: Any,
    unit: str | None,
    measured_at: Any = None,
    method: str | None = None,
    analyst_id: str | None = None,
    comments: str | None = None,
    source: str = "manual",
    import_batch: str | None = None,
    is_demo: bool = False,
    commit: bool = True,
) -> int:
    """Store one measurement exactly as provided. Non-numeric entries are kept in raw_value."""
    sid = normalise_sample_id(sample_id)
    if not sample_exists(conn, sid):
        raise RecordNotFoundError(f"Sample '{sid}' is not registered. Register it before adding measurements.")
    param = normalise_parameter(parameter)
    if param is None:
        raise InputError(f"Parameter '{parameter}' is not supported.")
    raw_text = None if raw_value is None or (isinstance(raw_value, float) and pd.isna(raw_value)) \
        else str(raw_value).strip()
    value, _status = parse_numeric(raw_value)
    raw_unit = _clean_text(unit)
    norm_unit = normalise_unit(raw_unit)
    ts = now_ts()
    cur = conn.execute(
        """INSERT INTO measurements(sample_id, parameter, raw_value, value, unit, raw_unit,
               measured_at, method, analyst_id, comments, source, import_batch, is_demo,
               created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (sid, param, raw_text if raw_text != "" else None, value, norm_unit, raw_unit,
         _clean_datetime(measured_at), _clean_text(method), _clean_text(analyst_id),
         _clean_text(comments), source, import_batch, int(is_demo), ts, ts),
    )
    mid = int(cur.lastrowid)
    if commit:
        conn.commit()
    return mid


def get_measurement(conn: sqlite3.Connection, measurement_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        """SELECT m.*, s.fluid_category, s.sample_name FROM measurements m
           JOIN samples s ON s.sample_id = m.sample_id WHERE m.measurement_id = ?""",
        (int(measurement_id),),
    ).fetchone()
    return dict(row) if row else None


def list_measurements(
    conn: sqlite3.Connection,
    sample_ids: Iterable[str] | None = None,
    parameters: Iterable[str] | None = None,
    categories: Iterable[str] | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    exclude_scope: str | None = None,
    data_origin: str = "all",
) -> pd.DataFrame:
    """Measurements joined with sample metadata, plus a canonical-unit value column.

    If ``exclude_scope`` is given, measurements excluded for that scope (or for
    'All analyses') are omitted.
    """
    sql = """SELECT m.*, s.sample_name, s.fluid_category, s.collection_date
             FROM measurements m JOIN samples s ON s.sample_id = m.sample_id WHERE 1=1"""
    params: list[Any] = []
    ids = [normalise_sample_id(i) for i in sample_ids] if sample_ids else []
    if ids:
        sql += f" AND m.sample_id IN ({','.join('?' * len(ids))})"
        params.extend(ids)
    ps = list(parameters) if parameters else []
    if ps:
        sql += f" AND m.parameter IN ({','.join('?' * len(ps))})"
        params.extend(ps)
    cats = list(categories) if categories else []
    if cats:
        sql += f" AND s.fluid_category IN ({','.join('?' * len(cats))})"
        params.extend(cats)
    if date_from:
        sql += " AND substr(COALESCE(m.measured_at, s.analysis_date, s.collection_date), 1, 10) >= ?"
        params.append(date_from.isoformat())
    if date_to:
        sql += " AND substr(COALESCE(m.measured_at, s.analysis_date, s.collection_date), 1, 10) <= ?"
        params.append(date_to.isoformat())
    if exclude_scope:
        sql += " AND (m.excluded_scope IS NULL OR m.excluded_scope NOT IN ('All analyses', ?))"
        params.append(exclude_scope)
    if data_origin == "user":
        sql += " AND m.is_demo = 0"
    elif data_origin == "demo":
        sql += " AND m.is_demo = 1"
    sql += " ORDER BY m.measured_at, m.measurement_id"
    df = pd.read_sql_query(sql, conn, params=params)
    df["canonical_value"] = [
        to_canonical(p, v, u) for p, v, u in zip(df["parameter"], df["value"], df["unit"])
    ] if not df.empty else pd.Series(dtype=float)
    df["canonical_value"] = pd.to_numeric(df["canonical_value"], errors="coerce")
    df["canonical_unit"] = df["parameter"].map(lambda p: PARAMETERS[p].canonical_unit) \
        if not df.empty else pd.Series(dtype=str)
    df["measured_date"] = pd.to_datetime(
        df["measured_at"].fillna(df["collection_date"]).str.slice(0, 10), errors="coerce"
    ) if not df.empty else pd.Series(dtype="datetime64[ns]")
    return df


EDITABLE_MEASUREMENT_FIELDS = ["value", "unit", "measured_at", "method", "analyst_id", "comments"]


def update_measurement(
    conn: sqlite3.Connection,
    measurement_id: int,
    changes: dict[str, Any],
    reason: str,
    performed_by: str | None = None,
    action: str = "EDIT",
    commit: bool = True,
) -> list[str]:
    """Audited edit of a measurement. raw_value is never modified.

    Changing value or unit supersedes previously resolved validation flags so
    the new value is re-validated from scratch.
    """
    current = get_measurement(conn, measurement_id)
    if current is None:
        raise RecordNotFoundError(f"Measurement {measurement_id} was not found.")
    if not (reason or "").strip():
        raise InputError("A reason is required for every measurement edit or correction.")
    clean: dict[str, Any] = {}
    for f, v in changes.items():
        if f not in EDITABLE_MEASUREMENT_FIELDS:
            raise InputError(f"Field '{f}' cannot be edited.")
        if f == "value":
            num, status = parse_numeric(v)
            if status != "ok":
                raise InputError(f"Revised value '{v}' is not a valid number.")
            clean[f] = num
        elif f == "unit":
            u = normalise_unit(v)
            if not is_known_unit(current["parameter"], u):
                raise InputError(f"Unit '{v}' is not supported for {current['parameter']}.")
            clean[f] = u
        elif f == "measured_at":
            clean[f] = _clean_datetime(v)
        else:
            clean[f] = _clean_text(v)
    changed = [f for f in clean if clean[f] != current.get(f)]
    if not changed:
        return []
    sets = ", ".join(f"{f} = ?" for f in changed)
    conn.execute(
        f"UPDATE measurements SET {sets}, updated_at = ? WHERE measurement_id = ?",
        [clean[f] for f in changed] + [now_ts(), int(measurement_id)],
    )
    for f in changed:
        original = current.get(f)
        if f == "value" and original is None:
            original = f"(no numeric value; entered as '{current.get('raw_value') or ''}')"
        log_audit(conn, "measurement", measurement_id, action, f, original, clean[f],
                  reason, performed_by)
    if {"value", "unit"} & set(changed):
        conn.execute(
            "UPDATE validation_flags SET superseded = 1 WHERE measurement_id = ? AND status != 'Open'",
            (int(measurement_id),),
        )
    if commit:
        conn.commit()
    return changed


def set_review_status(
    conn: sqlite3.Connection,
    measurement_id: int,
    status: str,
    note: str | None,
    excluded_scope: str | None = None,
    commit: bool = True,
) -> None:
    if status not in REVIEW_STATUSES:
        raise InputError(f"Unknown review status '{status}'.")
    if excluded_scope is not None and excluded_scope not in EXCLUSION_SCOPES:
        raise InputError(f"Unknown exclusion scope '{excluded_scope}'.")
    conn.execute(
        """UPDATE measurements SET review_status = ?, review_note = ?, excluded_scope = ?,
               updated_at = ? WHERE measurement_id = ?""",
        (status, note, excluded_scope, now_ts(), int(measurement_id)),
    )
    if commit:
        conn.commit()


# --------------------------------------------------------------------------
# Reference limits
# --------------------------------------------------------------------------

LIMIT_FIELDS = [
    "fluid_category", "parameter", "lower_limit", "upper_limit", "unit", "reference_source",
    "specification", "effective_date", "is_synthetic", "notes",
]


def _prepare_limit(data: dict[str, Any]) -> dict[str, Any]:
    category = data.get("fluid_category")
    if category not in FLUID_CATEGORIES:
        raise InputError("A valid fluid category is required.")
    param = normalise_parameter(data.get("parameter"))
    if param is None:
        raise InputError("A valid parameter is required.")
    unit = normalise_unit(data.get("unit")) or PARAMETERS[param].canonical_unit
    if not is_known_unit(param, unit):
        raise InputError(f"Unit '{unit}' is not supported for {param}.")
    lower, lower_status = parse_numeric(data.get("lower_limit"))
    upper, upper_status = parse_numeric(data.get("upper_limit"))
    if lower_status == "invalid" or upper_status == "invalid":
        raise InputError("Limits must be numeric.")
    if lower is None and upper is None:
        raise InputError("Provide at least a lower or an upper limit.")
    if lower is not None and upper is not None and lower > upper:
        raise InputError("Lower limit cannot be greater than upper limit.")
    source = _clean_text(data.get("reference_source"))
    if not source:
        raise InputError("Reference source is required (e.g. internal specification, client spec).")
    eff = _clean_date(data.get("effective_date"), "effective_date") or date.today().isoformat()
    return {
        "fluid_category": category, "parameter": param, "lower_limit": lower,
        "upper_limit": upper, "unit": unit, "reference_source": source,
        "specification": _clean_text(data.get("specification")), "effective_date": eff,
        "is_synthetic": int(bool(data.get("is_synthetic", False))),
        "notes": _clean_text(data.get("notes")),
    }


def add_reference_limit(
    conn: sqlite3.Connection,
    data: dict[str, Any],
    is_demo: bool = False,
    performed_by: str | None = None,
    commit: bool = True,
) -> int:
    clean = _prepare_limit(data)
    ts = now_ts()
    cols = [*LIMIT_FIELDS, "is_demo", "created_at", "updated_at"]
    cur = conn.execute(
        f"INSERT INTO reference_limits({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
        [clean[f] for f in LIMIT_FIELDS] + [int(is_demo), ts, ts],
    )
    lid = int(cur.lastrowid)
    log_audit(conn, "reference_limit", lid, "CREATE",
              revised_value=f"{clean['parameter']} [{clean['fluid_category']}] "
                            f"{clean['lower_limit']}–{clean['upper_limit']} {clean['unit']}",
              reason=clean["reference_source"], performed_by=performed_by)
    if commit:
        conn.commit()
    return lid


def update_reference_limit(
    conn: sqlite3.Connection,
    limit_id: int,
    changes: dict[str, Any],
    reason: str,
    performed_by: str | None = None,
) -> list[str]:
    row = conn.execute("SELECT * FROM reference_limits WHERE limit_id = ?", (int(limit_id),)).fetchone()
    if row is None:
        raise RecordNotFoundError(f"Reference limit {limit_id} was not found.")
    if not (reason or "").strip():
        raise InputError("A reason is required when changing a reference limit.")
    current = dict(row)
    clean = _prepare_limit({**current, **changes})
    changed = [f for f in LIMIT_FIELDS if clean[f] != current[f]]
    if "active" in changes and int(bool(changes["active"])) != current["active"]:
        changed.append("active")
        clean["active"] = int(bool(changes["active"]))
    if not changed:
        return []
    with transaction(conn):
        sets = ", ".join(f"{f} = ?" for f in changed)
        conn.execute(
            f"UPDATE reference_limits SET {sets}, updated_at = ? WHERE limit_id = ?",
            [clean[f] for f in changed] + [now_ts(), int(limit_id)],
        )
        for f in changed:
            log_audit(conn, "reference_limit", limit_id, "UPDATE", f, current[f], clean[f],
                      reason, performed_by)
    return changed


def list_reference_limits(conn: sqlite3.Connection, active_only: bool = False) -> pd.DataFrame:
    sql = "SELECT * FROM reference_limits"
    if active_only:
        sql += " WHERE active = 1"
    sql += " ORDER BY fluid_category, parameter, effective_date DESC"
    return pd.read_sql_query(sql, conn)


# --------------------------------------------------------------------------
# Validation flags (persistence only; detection lives in validation.py)
# --------------------------------------------------------------------------

def list_flags(
    conn: sqlite3.Connection,
    status: str | None = "Open",
    sample_ids: Iterable[str] | None = None,
    include_superseded: bool = False,
) -> pd.DataFrame:
    sql = """SELECT f.*, m.sample_id, m.parameter, m.raw_value, m.value, m.unit, m.measured_at,
                    m.review_status, m.is_demo, s.fluid_category, s.sample_name
             FROM validation_flags f
             JOIN measurements m ON m.measurement_id = f.measurement_id
             JOIN samples s ON s.sample_id = m.sample_id WHERE 1=1"""
    params: list[Any] = []
    if status:
        sql += " AND f.status = ?"
        params.append(status)
    if not include_superseded:
        sql += " AND f.superseded = 0"
    ids = [normalise_sample_id(i) for i in sample_ids] if sample_ids else []
    if ids:
        sql += f" AND m.sample_id IN ({','.join('?' * len(ids))})"
        params.extend(ids)
    sql += """ ORDER BY CASE f.severity WHEN 'High' THEN 0 WHEN 'Medium' THEN 1 ELSE 2 END,
               m.sample_id, m.parameter"""
    return pd.read_sql_query(sql, conn, params=params)


# --------------------------------------------------------------------------
# Demo data management and integrity
# --------------------------------------------------------------------------

def demo_data_present(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM samples WHERE is_demo = 1 LIMIT 1").fetchone() is not None


def remove_demo_data(conn: sqlite3.Connection, performed_by: str | None = None) -> dict[str, Any]:
    """Delete only demonstration records.

    A demo sample that has user-entered measurements attached is *kept* (along
    with all of its measurements) so that no user record is ever removed.
    """
    protected = [r[0] for r in conn.execute(
        """SELECT DISTINCT s.sample_id FROM samples s JOIN measurements m ON m.sample_id = s.sample_id
           WHERE s.is_demo = 1 AND m.is_demo = 0"""
    ).fetchall()]
    with transaction(conn):
        placeholder = ",".join("?" * len(protected)) if protected else "''"
        n_meas = conn.execute(
            f"""DELETE FROM measurements WHERE is_demo = 1
                AND sample_id NOT IN ({placeholder})""", protected,
        ).rowcount
        n_samples = conn.execute(
            f"DELETE FROM samples WHERE is_demo = 1 AND sample_id NOT IN ({placeholder})", protected
        ).rowcount
        n_limits = conn.execute("DELETE FROM reference_limits WHERE is_demo = 1").rowcount
        log_audit(conn, "system", None, "REMOVE_DEMO_DATA",
                  original_value=f"{n_samples} samples, {n_meas} measurements, {n_limits} limits",
                  reason="Demonstration data removed by user"
                         + (f"; kept demo samples with user data: {', '.join(protected)}" if protected else ""),
                  performed_by=performed_by)
    return {"samples": n_samples, "measurements": n_meas, "limits": n_limits, "protected": protected}


def integrity_report(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Run database integrity checks. Each item: check, status ('Pass'/'Attention'), detail."""
    results: list[dict[str, Any]] = []

    def add(check: str, ok: bool, detail: str) -> None:
        results.append({"Check": check, "Status": "Pass" if ok else "Attention", "Detail": detail})

    ic = conn.execute("PRAGMA integrity_check").fetchone()[0]
    add("SQLite structural integrity", ic == "ok", ic)
    fk = conn.execute("PRAGMA foreign_key_check").fetchall()
    add("Foreign-key relationships", not fk,
        "All measurements and flags link to existing parents." if not fk else f"{len(fk)} violations")
    orphans = conn.execute(
        "SELECT COUNT(*) FROM measurements m LEFT JOIN samples s ON s.sample_id = m.sample_id "
        "WHERE s.sample_id IS NULL").fetchone()[0]
    add("Orphaned measurements", orphans == 0, f"{orphans} measurements without a sample")
    no_unit = conn.execute("SELECT COUNT(*) FROM measurements WHERE unit IS NULL").fetchone()[0]
    add("Measurements with a unit", no_unit == 0, f"{no_unit} measurements without a unit")
    unknown_units = 0
    for p, u in conn.execute("SELECT parameter, unit FROM measurements WHERE unit IS NOT NULL"):
        if not is_known_unit(p, u):
            unknown_units += 1
    add("Recognised units", unknown_units == 0, f"{unknown_units} measurements with unrecognised units")
    missing = conn.execute("SELECT COUNT(*) FROM measurements WHERE value IS NULL").fetchone()[0]
    add("Numeric values present", missing == 0, f"{missing} measurements without a usable numeric value")
    empty = conn.execute(
        "SELECT COUNT(*) FROM samples s WHERE NOT EXISTS "
        "(SELECT 1 FROM measurements m WHERE m.sample_id = s.sample_id)").fetchone()[0]
    add("Samples with measurements", empty == 0, f"{empty} samples awaiting analysis")
    inc = len(incomplete_samples(conn))
    add("Complete sample metadata", inc == 0, f"{inc} samples missing required descriptive fields")
    triggers = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    ok = {"audit_log_no_update", "audit_log_no_delete"} <= triggers
    add("Audit log protection", ok, "Append-only triggers installed" if ok else "Triggers missing")
    return results


def table_counts(conn: sqlite3.Connection) -> dict[str, int]:
    return {
        t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        for t in ("samples", "measurements", "reference_limits", "validation_flags", "audit_log")
    }
