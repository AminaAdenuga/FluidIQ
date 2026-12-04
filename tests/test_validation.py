import pandas as pd
import pytest

from fluidiq import database as db
from fluidiq.validation import detect_issues, review_measurement, robust_z_scores, run_validation
from tests.conftest import add


def open_flags(conn):
    f = db.list_flags(conn, status="Open")
    return {(int(r.measurement_id), r.flag_type) for r in f.itertuples()}


def test_missing_value_detected(conn, sample):
    mid = add(conn, sample, "Chloride", "", "mg/L")
    run_validation(conn)
    assert (mid, "MISSING_VALUE") in open_flags(conn)


@pytest.mark.parametrize("raw", ["abc", "<0.5", "8..1", "N/A"])
def test_invalid_numeric_detected(conn, sample, raw):
    mid = add(conn, sample, "Turbidity", raw, "NTU")
    run_validation(conn)
    assert (mid, "INVALID_NUMERIC") in open_flags(conn)
    reason = db.list_flags(conn).query("measurement_id == @mid")["reason"].iloc[0]
    assert raw in reason


def test_implausible_values(conn, sample):
    m1 = add(conn, sample, "pH", "15.2", "pH units")
    m2 = add(conn, sample, "Turbidity", "-3", "NTU")
    m3 = add(conn, sample, "pH", "8.1", "pH units", "2026-03-04")
    run_validation(conn)
    flags = open_flags(conn)
    assert (m1, "IMPLAUSIBLE") in flags and (m2, "IMPLAUSIBLE") in flags
    assert (m3, "IMPLAUSIBLE") not in flags


def test_unit_checks(conn, sample):
    m1 = add(conn, sample, "Chloride", "44", "ppm")
    m2 = add(conn, sample, "Conductivity", "2.1", "mS/cm")
    m3 = add(conn, sample, "Chloride", "50", None, "2026-03-05")
    run_validation(conn)
    flags = open_flags(conn)
    assert (m1, "UNIT_UNRECOGNISED") in flags
    assert (m2, "UNIT_NONCANONICAL") in flags
    assert (m3, "UNIT_UNRECOGNISED") in flags


def test_duplicates_and_conflicting_replicates(conn, sample):
    m1 = add(conn, sample, "pH", "8.10", "pH units")
    m2 = add(conn, sample, "pH", "8.1", "pH units")          # exact duplicate
    m3 = add(conn, sample, "Conductivity", "2000", "µS/cm")
    m4 = add(conn, sample, "Conductivity", "2.0", "mS/cm")   # same value, other unit -> duplicate
    m5 = add(conn, sample, "Chloride", "200", "mg/L")
    m6 = add(conn, sample, "Chloride", "260", "mg/L")        # conflicting replicate
    run_validation(conn)
    flags = open_flags(conn)
    assert (m2, "DUPLICATE") in flags and (m1, "DUPLICATE") not in flags
    assert (m4, "DUPLICATE") in flags
    assert (m5, "POSSIBLE_DUPLICATE") in flags and (m6, "POSSIBLE_DUPLICATE") in flags
    assert len(db.list_measurements(conn)) == 6  # nothing deleted


def test_parameter_applicability(conn):
    db.create_sample(conn, {"sample_id": "DF-1", "sample_name": "mud", "fluid_category": "Drilling Fluid"})
    mid = add(conn, "DF-1", "Turbidity", "5", "NTU")
    run_validation(conn)
    assert (mid, "NOT_APPLICABLE") in open_flags(conn)


def test_statistical_outlier(conn, sample):
    vals = [240, 250, 235, 260, 245, 255, 238, 252, 248]
    for i, v in enumerate(vals):
        db.create_sample(conn, {"sample_id": f"CW-{i + 10}", "sample_name": "x", "fluid_category": "Cooling Water"})
        add(conn, f"CW-{i + 10}", "Chloride", str(v), "mg/L", f"2026-03-{i + 1:02d}")
    out = add(conn, sample, "Chloride", "1180", "mg/L")
    run_validation(conn)
    flags = open_flags(conn)
    assert (out, "STAT_OUTLIER") in flags
    assert sum(1 for _, t in flags if t == "STAT_OUTLIER") == 1


def test_outlier_needs_minimum_sample_size(conn, sample):
    for i, v in enumerate([240, 250, 1180]):
        add(conn, sample, "Chloride", str(v), "mg/L", f"2026-03-{i + 1:02d}")
    run_validation(conn)
    assert not any(t == "STAT_OUTLIER" for _, t in open_flags(conn))


def test_robust_z_zero_dispersion():
    assert robust_z_scores(pd.Series([5.0] * 10)) is None


def test_limit_flags(conn, sample):
    db.add_reference_limit(conn, {"fluid_category": "Cooling Water", "parameter": "pH", "lower_limit": 7.5,
                                  "upper_limit": 8.8, "unit": "pH units", "reference_source": "Test spec",
                                  "effective_date": "2026-01-01"})
    hi = add(conn, sample, "pH", "9.1", "pH units")
    lo = add(conn, sample, "pH", "7.0", "pH units", "2026-03-03")
    ok = add(conn, sample, "pH", "8.0", "pH units", "2026-03-04")
    run_validation(conn)
    flags = open_flags(conn)
    assert (hi, "ABOVE_LIMIT") in flags and (lo, "BELOW_LIMIT") in flags
    assert not any(m == ok for m, _ in flags)


def test_validation_never_modifies_values(conn, sample):
    mid = add(conn, sample, "pH", "15.2", "pH units")
    run_validation(conn)
    m = db.get_measurement(conn, mid)
    assert m["raw_value"] == "15.2" and m["value"] == 15.2


def test_detect_issues_empty():
    assert detect_issues(pd.DataFrame()) == []


# ---------------------------------------------------------------- review actions

def test_confirm_resolves_and_stays_resolved(conn, sample):
    mid = add(conn, sample, "pH", "15.2", "pH units")
    run_validation(conn)
    review_measurement(conn, mid, "Confirm", "Verified on second meter", "QA-1")
    run_validation(conn)
    assert not any(m == mid for m, _ in open_flags(conn))
    assert db.get_measurement(conn, mid)["review_status"] == "Confirmed"
    a = db.list_audit(conn, "measurement", [str(mid)])
    assert "CONFIRM" in a["action"].tolist()


def test_correct_preserves_original_in_audit(conn, sample):
    mid = add(conn, sample, "pH", "81", "pH units")
    run_validation(conn)
    assert (mid, "IMPLAUSIBLE") in open_flags(conn)
    review_measurement(conn, mid, "Correct", "Decimal point missed", "QA-1", revised_value="8.1")
    m = db.get_measurement(conn, mid)
    assert m["value"] == 8.1 and m["raw_value"] == "81" and m["review_status"] == "Corrected"
    a = db.list_audit(conn, "measurement", [str(mid)])
    corr = a[a["action"] == "CORRECT"].iloc[0]
    assert (corr["original_value"], corr["revised_value"], corr["reason"]) == ("81.0", "8.1", "Decimal point missed")
    assert not any(m_ == mid for m_, _ in open_flags(conn))


def test_correction_revalidates_new_value(conn, sample):
    mid = add(conn, sample, "pH", "81", "pH units")
    run_validation(conn)
    review_measurement(conn, mid, "Correct", "Wrong again", revised_value="18")
    assert (mid, "IMPLAUSIBLE") in open_flags(conn)  # new value is checked afresh


def test_retain_and_exclude(conn, sample):
    m1 = add(conn, sample, "pH", "15.2", "pH units")
    m2 = add(conn, sample, "Turbidity", "abc", "NTU")
    run_validation(conn)
    review_measurement(conn, m1, "Retain with explanation", "Concentrated acid dosing event")
    review_measurement(conn, m2, "Exclude from analysis", "Unreadable bench sheet", exclusion_scope="Reports")
    assert db.get_measurement(conn, m1)["review_status"] == "Retained"
    m = db.get_measurement(conn, m2)
    assert m["review_status"] == "Excluded" and m["excluded_scope"] == "Reports"
    assert len(db.list_measurements(conn)) == 2  # excluded, not deleted
    review_measurement(conn, m2, "Reinstate", "Bench sheet recovered")
    assert db.get_measurement(conn, m2)["excluded_scope"] is None


def test_review_requires_reason(conn, sample):
    mid = add(conn, sample, "pH", "15.2", "pH units")
    with pytest.raises(db.InputError):
        review_measurement(conn, mid, "Confirm", "  ")
    with pytest.raises(db.InputError):
        review_measurement(conn, mid, "Correct", "x")  # no revised value
