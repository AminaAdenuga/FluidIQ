import pytest

from fluidiq import analysis, database as db, demo_data
from fluidiq.config import SYNTHETIC_LABEL


def test_demo_dataset_contents(conn):
    res = demo_data.load_demo_data(conn)
    assert res["samples"] == 32 and res["limits"] == len(demo_data.DEMO_LIMITS)
    s = db.list_samples(conn)
    assert s["sample_id"].str.startswith("DEMO-").all() and s["is_demo"].all()
    assert s["description"].str.contains(SYNTHETIC_LABEL, regex=False).all()
    lims = db.list_reference_limits(conn)
    assert lims["is_synthetic"].all() and lims["reference_source"].str.contains("SYNTHETIC").all()
    types = set(db.list_flags(conn)["flag_type"])
    for t in ("MISSING_VALUE", "INVALID_NUMERIC", "DUPLICATE", "IMPLAUSIBLE", "STAT_OUTLIER",
              "ABOVE_LIMIT", "BELOW_LIMIT", "UNIT_UNRECOGNISED", "UNIT_NONCANONICAL"):
        assert t in types, t
    with pytest.raises(db.FluidIQError):
        demo_data.load_demo_data(conn)  # no double loading


def test_demo_removal_keeps_user_data(conn, sample):
    demo_data.load_demo_data(conn)
    db.add_measurement(conn, "DEMO-PW-001", "pH", "7.0", "pH units", "2026-09-01")  # user data on a demo sample
    db.add_measurement(conn, sample, "pH", "8.0", "pH units", "2026-09-01")
    res = db.remove_demo_data(conn)
    assert res["protected"] == ["DEMO-PW-001"]
    ids = set(db.list_samples(conn)["sample_id"])
    assert ids == {"CW-001", "DEMO-PW-001"}
    m = db.list_measurements(conn)
    assert (m["is_demo"] == 0).sum() == 2
    assert db.list_reference_limits(conn).empty
    assert "REMOVE_DEMO_DATA" in db.list_audit(conn, "system")["action"].tolist()


def test_persistence_across_connections(tmp_path):
    path = tmp_path / "persist.db"
    c1 = db.get_connection(path)
    db.create_sample(c1, {"sample_id": "P-1", "sample_name": "x", "fluid_category": "Other"})
    db.add_measurement(c1, "P-1", "pH", "7", "pH units")
    c1.close()
    c2 = db.get_connection(path)
    assert db.get_sample(c2, "P-1") is not None
    assert len(db.list_measurements(c2)) == 1
    c2.close()


def test_kpis_and_stats(conn):
    demo_data.load_demo_data(conn)
    s, m = db.list_samples(conn), db.list_measurements(conn)
    k = analysis.dashboard_kpis(conn, s, m)
    assert k["total_samples"] == 32 and k["total_measurements"] == len(m)
    assert k["awaiting_analysis"] == 2
    assert k["requiring_review"] > 0 and k["categories"] == 5
    stats = analysis.descriptive_stats(m)
    ph = stats[stats["Parameter"] == "pH"].iloc[0]
    assert ph["Records"] == ph["n (usable)"] + ph["Missing / unusable"]


def test_relationship_sample_size_guard(conn):
    demo_data.load_demo_data(conn)
    m = db.list_measurements(conn)
    small = m[m["sample_id"].isin(["DEMO-CW-001", "DEMO-CW-002", "DEMO-CW-003", "DEMO-CW-004"])]
    r = analysis.relationship(small, "Conductivity", "Chloride")
    assert not r.sufficient and r.pearson is None
    big = analysis.relationship(m, "Conductivity", "Chloride")
    assert big.sufficient and big.n_pairs >= 10
    assert "does not indicate cause" in big.message


def test_sample_observations(conn):
    demo_data.load_demo_data(conn)
    obs = analysis.sample_observations(conn, "DEMO-CW-004")
    assert any("above the configured range" in o for o in obs)
    assert analysis.sample_observations(conn, "DEMO-CW-006")[0].startswith("No measurements")


def test_public_demo_detection(monkeypatch):
    from fluidiq import config
    monkeypatch.setenv("FLUIDIQ_PUBLIC_DEMO", "1")
    assert config.is_public_demo()
    monkeypatch.setenv("FLUIDIQ_PUBLIC_DEMO", "0")
    assert not config.is_public_demo()
