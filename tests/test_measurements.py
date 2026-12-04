import sqlite3

import pytest

from fluidiq import database as db
from tests.conftest import add


def test_store_measurement(conn, sample):
    mid = add(conn, sample, "Conductivity", "2150", "uS/cm")
    m = db.get_measurement(conn, mid)
    assert m["raw_value"] == "2150"
    assert m["value"] == 2150.0
    assert m["unit"] == "µS/cm"          # spelling normalised
    assert m["raw_unit"] == "uS/cm"      # original kept
    assert m["review_status"] == "Unreviewed"


def test_non_numeric_kept_verbatim(conn, sample):
    mid = add(conn, sample, "Turbidity", "<0.5", "NTU")
    m = db.get_measurement(conn, mid)
    assert m["raw_value"] == "<0.5" and m["value"] is None


def test_measurement_requires_registered_sample(conn):
    with pytest.raises(db.RecordNotFoundError):
        add(conn, "NOPE-1", "pH", "7", "pH units")


def test_unknown_parameter_rejected(conn, sample):
    with pytest.raises(db.InputError):
        add(conn, sample, "Colour", "5", "Hazen")


def test_canonical_conversion_in_listing(conn, sample):
    add(conn, sample, "Conductivity", "2.15", "mS/cm")
    df = db.list_measurements(conn)
    assert df["canonical_value"].iloc[0] == pytest.approx(2150)
    assert df["value"].iloc[0] == pytest.approx(2.15)  # stored value untouched


def test_edit_is_audited_and_raw_value_preserved(conn, sample):
    mid = add(conn, sample, "pH", "8.9", "pH units")
    db.update_measurement(conn, mid, {"value": "7.9"}, "Transcription error", "AN-02")
    m = db.get_measurement(conn, mid)
    assert m["value"] == 7.9 and m["raw_value"] == "8.9"
    a = db.list_audit(conn, "measurement", [str(mid)]).iloc[0]
    assert (a["original_value"], a["revised_value"], a["reason"]) == ("8.9", "7.9", "Transcription error")
    assert a["timestamp"]


def test_edit_rejects_invalid_value_and_unit(conn, sample):
    mid = add(conn, sample, "pH", "8.9", "pH units")
    with pytest.raises(db.InputError):
        db.update_measurement(conn, mid, {"value": "abc"}, "reason")
    with pytest.raises(db.InputError):
        db.update_measurement(conn, mid, {"unit": "mg/L"}, "reason")
    with pytest.raises(db.InputError):
        db.update_measurement(conn, mid, {"value": "7"}, "")


def test_exclusion_scope_filters_analysis(conn, sample):
    m1 = add(conn, sample, "pH", "8.0", "pH units")
    add(conn, sample, "pH", "8.1", "pH units", "2026-03-03")
    db.set_review_status(conn, m1, "Excluded", "bad probe", "Fluid Analysis workspace")
    assert len(db.list_measurements(conn, exclude_scope="Fluid Analysis workspace")) == 1
    assert len(db.list_measurements(conn, exclude_scope="Reports")) == 2


def test_database_relationships(conn, sample):
    mid = add(conn, sample, "pH", "8.0", "pH units")
    # A sample with measurements cannot be deleted (ON DELETE RESTRICT)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM samples WHERE sample_id = ?", (sample,))
    conn.rollback()
    # Measurements cannot reference a non-existent sample
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO measurements(sample_id, parameter, source, created_at, updated_at) "
                     "VALUES ('GHOST', 'pH', 'manual', 'x', 'x')")
    conn.rollback()
    # Flags are removed with their measurement (ON DELETE CASCADE)
    conn.execute("INSERT INTO validation_flags(measurement_id, flag_type, severity, reason, detected_at) "
                 "VALUES (?, 'X', 'Low', 'r', 'now')", (mid,))
    conn.execute("DELETE FROM measurements WHERE measurement_id = ?", (mid,))
    assert conn.execute("SELECT COUNT(*) FROM validation_flags").fetchone()[0] == 0
    # Check constraints
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO samples(sample_id, sample_name, fluid_category, created_at, updated_at) "
                     "VALUES ('Z-1', 'z', 'Lava', 'x', 'x')")
    conn.rollback()
    assert all(r["Status"] == "Pass" for r in db.integrity_report(conn)
               if r["Check"] in ("SQLite structural integrity", "Foreign-key relationships", "Audit log protection"))
