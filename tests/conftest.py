"""Shared fixtures: every test gets its own temporary SQLite database."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fluidiq import database as db  # noqa: E402


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    monkeypatch.setenv("FLUIDIQ_DB_PATH", str(path))
    c = db.get_connection(path)
    yield c
    c.close()


@pytest.fixture()
def sample(conn):
    return db.create_sample(conn, {
        "sample_id": "cw-001", "sample_name": "Cooling basin", "fluid_category": "Cooling Water",
        "sample_source": "Basin", "collection_location": "Unit 1", "collection_date": "2026-03-01",
        "analysis_date": "2026-03-02", "analyst_id": "AN-01",
    })


def add(conn, sample_id, parameter, raw, unit, when="2026-03-02 10:00"):
    return db.add_measurement(conn, sample_id, parameter, raw, unit, when)
