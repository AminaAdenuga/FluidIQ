"""Headless UI tests using Streamlit's AppTest harness."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from fluidiq import database as db, demo_data

ROOT = Path(__file__).resolve().parent.parent
PAGES = sorted(str(p) for p in (ROOT / "views").glob("*.py"))


@pytest.fixture()
def demo_db(tmp_path, monkeypatch):
    path = tmp_path / "ui.db"
    monkeypatch.setenv("FLUIDIQ_DB_PATH", str(path))
    c = db.get_connection(path)
    demo_data.load_demo_data(c)
    c.close()
    return path


@pytest.mark.parametrize("page", PAGES, ids=lambda p: Path(p).stem)
def test_page_renders_with_data(demo_db, page):
    at = AppTest.from_file(page, default_timeout=60).run()
    assert not at.exception, [e.value for e in at.exception]


@pytest.mark.parametrize("page", PAGES, ids=lambda p: Path(p).stem)
def test_page_renders_empty_database(tmp_path, monkeypatch, page):
    monkeypatch.setenv("FLUIDIQ_DB_PATH", str(tmp_path / "empty.db"))
    at = AppTest.from_file(page, default_timeout=60).run()
    assert not at.exception, [e.value for e in at.exception]


def test_register_sample_through_ui(demo_db):
    at = AppTest.from_file(str(ROOT / "views" / "samples.py"), default_timeout=60).run()
    at.text_input[0].input("UI-TEST-1")
    at.text_input[1].input("UI registered sample")
    at.button[0].click().run()
    assert not at.exception
    c = db.get_connection(demo_db)
    assert db.get_sample(c, "UI-TEST-1")["sample_name"] == "UI registered sample"
    # Duplicate registration through the UI is refused
    at.button[0].click().run()
    assert any("already registered" in e.value for e in at.error)
    assert len(db.list_samples(c, search="UI-TEST-1")) == 1
    c.close()


def test_load_demo_through_ui(tmp_path, monkeypatch):
    path = tmp_path / "fresh.db"
    monkeypatch.setenv("FLUIDIQ_DB_PATH", str(path))
    at = AppTest.from_file(str(ROOT / "views" / "data_management.py"), default_timeout=90).run()
    btn = next(b for b in at.button if b.label == "Load demonstration data")
    btn.click().run()
    assert not at.exception
    c = db.get_connection(path)
    assert db.demo_data_present(c)
    c.close()


def test_public_demo_autoloads_and_protects_demo(tmp_path, monkeypatch):
    path = tmp_path / "public.db"
    monkeypatch.setenv("FLUIDIQ_DB_PATH", str(path))
    monkeypatch.setenv("FLUIDIQ_PUBLIC_DEMO", "1")
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=90).run()
    assert not at.exception, [e.value for e in at.exception]
    c = db.get_connection(path)
    assert db.demo_data_present(c)  # empty hosted database was seeded
    c.close()
    at = AppTest.from_file(str(ROOT / "views" / "data_management.py"), default_timeout=60).run()
    btn = next(b for b in at.button if b.label == "Remove demonstration data")
    assert btn.disabled
