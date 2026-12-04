import pandas as pd
import pytest

from fluidiq import database as db
from fluidiq.limits import ABOVE, BELOW, NO_LIMIT, REVIEW, WITHIN, evaluate, evaluate_frame


@pytest.fixture()
def limits(conn):
    for lo, hi, eff in ((None, 300, "2026-01-01"), (None, 250, "2026-06-01")):
        db.add_reference_limit(conn, {"fluid_category": "Cooling Water", "parameter": "Chloride",
                                      "lower_limit": lo, "upper_limit": hi, "unit": "mg/L",
                                      "reference_source": "Test", "effective_date": eff, "is_synthetic": True})
    db.add_reference_limit(conn, {"fluid_category": "Drilling Fluid", "parameter": "Density",
                                  "lower_limit": 1.1, "upper_limit": 1.4, "unit": "g/cm³",
                                  "reference_source": "Test", "effective_date": "2026-01-01"})
    return db.list_reference_limits(conn, active_only=True)


def test_statuses(limits):
    assert evaluate("Chloride", 200, "mg/L", "Cooling Water", "2026-03-01", limits).status == WITHIN
    assert evaluate("Chloride", 320, "mg/L", "Cooling Water", "2026-03-01", limits).status == ABOVE
    assert evaluate("Density", 1050, "kg/m³", "Drilling Fluid", "2026-03-01", limits).status == BELOW
    assert evaluate("pH", 7, "pH units", "Cooling Water", "2026-03-01", limits).status == NO_LIMIT
    assert evaluate("Chloride", None, "mg/L", "Cooling Water", "2026-03-01", limits).status == REVIEW
    assert evaluate("Chloride", 44, "ppm", "Cooling Water", "2026-03-01", limits).status == REVIEW


def test_effective_date_selection(limits):
    # 280 mg/L: within the January limit (<=300) but above the June limit (<=250)
    assert evaluate("Chloride", 280, "mg/L", "Cooling Water", "2026-03-01", limits).status == WITHIN
    assert evaluate("Chloride", 280, "mg/L", "Cooling Water", "2026-07-01", limits).status == ABOVE
    assert evaluate("Chloride", 280, "mg/L", "Cooling Water", "2025-12-01", limits).status == NO_LIMIT


def test_unit_conversion_and_boundaries(limits):
    r = evaluate("Density", 1.4, "g/cm³", "Drilling Fluid", None, limits)
    assert r.status == WITHIN  # boundary is inclusive
    r = evaluate("Density", 1250, "kg/m³", "Drilling Fluid", None, limits)
    assert r.status == WITHIN and r.lower == pytest.approx(1100)  # limit shown in measurement's unit


def test_explanations_are_not_compliance_claims(limits):
    r = evaluate("Chloride", 320, "mg/L", "Cooling Water", "2026-03-01", limits)
    assert "synthetic" in r.explanation
    for word in ("compliant", "safe", "pass", "fail"):
        assert word not in r.explanation.lower()


def test_limit_input_validation(conn):
    base = {"fluid_category": "Cooling Water", "parameter": "pH", "unit": "pH units", "reference_source": "S"}
    with pytest.raises(db.InputError):
        db.add_reference_limit(conn, {**base})  # no limits
    with pytest.raises(db.InputError):
        db.add_reference_limit(conn, {**base, "lower_limit": 9, "upper_limit": 7})
    with pytest.raises(db.InputError):
        db.add_reference_limit(conn, {**base, "lower_limit": 7, "reference_source": ""})
    with pytest.raises(db.InputError):
        db.add_reference_limit(conn, {**base, "lower_limit": 7, "unit": "mg/L"})


def test_update_and_deactivate_limit(conn, limits):
    lid = int(limits.iloc[0]["limit_id"])
    changed = db.update_reference_limit(conn, lid, {"active": False}, "Superseded by client spec")
    assert changed == ["active"]
    assert lid not in db.list_reference_limits(conn, active_only=True)["limit_id"].tolist()
    assert db.list_audit(conn, "reference_limit", [str(lid)])["action"].tolist()[0] == "UPDATE"


def test_evaluate_frame_empty():
    out = evaluate_frame(pd.DataFrame(columns=["parameter"]), pd.DataFrame())
    assert "limit_status" in out.columns
