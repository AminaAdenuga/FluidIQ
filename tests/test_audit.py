import sqlite3

import pytest

from fluidiq import database as db


def test_audit_log_is_append_only(conn, sample):
    assert len(db.list_audit(conn)) == 1
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("UPDATE audit_log SET reason = 'tampered'")
    conn.rollback()
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("DELETE FROM audit_log")
    conn.rollback()
    assert len(db.list_audit(conn)) == 1


def test_audit_fields(conn, sample):
    mid = db.add_measurement(conn, sample, "pH", "8.0", "pH units", "2026-03-02")
    db.update_measurement(conn, mid, {"value": 8.2}, "Recalibrated", "AN-09")
    a = db.list_audit(conn, "measurement", [str(mid)]).iloc[0]
    for col in ("timestamp", "original_value", "revised_value", "reason", "performed_by"):
        assert a[col]
    assert a["performed_by"] == "AN-09"
