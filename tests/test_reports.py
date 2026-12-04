import io

import pandas as pd

from fluidiq import database as db, reports
from fluidiq.validation import review_measurement, run_validation
from tests.conftest import add


def _setup(conn, sample):
    db.add_reference_limit(conn, {"fluid_category": "Cooling Water", "parameter": "Chloride", "upper_limit": 350,
                                  "unit": "mg/L", "reference_source": "Demo", "effective_date": "2026-01-01",
                                  "is_synthetic": True})
    add(conn, sample, "Chloride", "1180", "mg/L")
    mid = add(conn, sample, "pH", "81", "pH units")
    add(conn, sample, "Turbidity", "<0.5", "NTU")
    run_validation(conn)
    review_measurement(conn, mid, "Correct", "Decimal point", revised_value="8.1")


def test_pdf_report(conn, sample):
    _setup(conn, sample)
    pdf = reports.build_sample_report_pdf(conn, [sample], prepared_by="AN-01")
    assert pdf.startswith(b"%PDF") and pdf.rstrip().endswith(b"%%EOF")
    assert len(pdf) > 3000


def test_pdf_multi_sample_and_demo(conn, sample):
    from fluidiq import demo_data
    demo_data.load_demo_data(conn)
    pdf = reports.build_sample_report_pdf(conn, [sample, "DEMO-CW-004", "DEMO-CW-006"])
    assert pdf.startswith(b"%PDF")


def test_pdf_unknown_sample(conn):
    import pytest
    with pytest.raises(db.FluidIQError):
        reports.build_sample_report_pdf(conn, ["NOPE"])
    with pytest.raises(db.FluidIQError):
        reports.build_sample_report_pdf(conn, [])


def test_csv_report(conn, sample):
    _setup(conn, sample)
    df = pd.read_csv(io.BytesIO(reports.sample_results_csv(conn, [sample])), encoding="utf-8-sig")
    assert len(df) == 3
    row = df[df["parameter"] == "Chloride"].iloc[0]
    assert row["limit_status"] == "Above configured range"
    assert bool(row["limit_synthetic"])
    ph = df[df["parameter"] == "pH"].iloc[0]
    assert str(ph["raw_value"]) == "81" and ph["value"] == 8.1 and ph["review_status"] == "Corrected"


def test_correction_history(conn, sample):
    _setup(conn, sample)
    h = reports.correction_history(conn, sample)
    assert "CORRECT" in h["action"].tolist()


def test_missing_values_not_rendered_as_nan():
    assert reports._present(float("nan")) is False
    assert reports._present(None) is False
    assert reports._present("  ") is False
    assert reports._present("note") is True
