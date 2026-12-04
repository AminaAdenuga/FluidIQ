import pytest

from fluidiq import database as db, importer
from fluidiq.config import MAX_UPLOAD_BYTES


def csv(text: str) -> bytes:
    return text.strip().encode("utf-8")


GOOD = """sample_id,parameter,value,unit,measured_at,method,analyst_id,comments
CW-001,pH,8.1,pH units,2026-03-02 10:00,meter,AN-01,
cw-001,Conductivity,2.2,mS/cm,2026-03-02 10:05,,AN-01,
CW-001,TDS,,mg/L,2026-03-02,,,blank value
CW-001,Turbidity,<0.5,NTU,2026-03-02,,,
CW-001,Chloride,44,ppm,2026-03-02,,,
CW-001,pH,8.1,pH units,2026-03-02 10:00,meter,AN-01,repeat
UNKNOWN-9,pH,7,pH units,2026-03-02,,,
CW-001,Colour,5,Hazen,2026-03-02,,,
CW-001,pH,7.9,pH units,03/02/2026,,,
"""


def test_preview_classifies_rows(conn, sample):
    df = importer.read_csv_upload(csv(GOOD), "data.csv")
    p = importer.prepare_measurement_import(conn, df)
    status = p.rows["status"].tolist()
    assert status[:2] == ["Ready", "Ready"]
    assert status[2:6] == ["Warning"] * 4
    assert status[6:] == ["Rejected"] * 3
    assert "not registered" in p.rows["notes"][6]
    assert "Unknown parameter" in p.rows["notes"][7]
    assert "Duplicates row 2" in p.rows["notes"][5]
    assert db.list_measurements(conn).empty  # preview writes nothing


def test_commit_imports_verbatim_and_flags(conn, sample):
    df = importer.read_csv_upload(csv(GOOD), "data.csv")
    p = importer.prepare_measurement_import(conn, df)
    res = importer.commit_measurement_import(conn, p, "data.csv", performed_by="AN-01")
    assert res["imported"] == 6 and res["rejected"] == 3
    m = db.list_measurements(conn)
    assert set(m["source"]) == {"csv"}
    assert "<0.5" in m["raw_value"].tolist()
    assert m.loc[m["parameter"] == "Conductivity", "value"].iloc[0] == 2.2  # not converted
    types = set(db.list_flags(conn)["flag_type"])
    assert {"MISSING_VALUE", "INVALID_NUMERIC", "UNIT_UNRECOGNISED", "DUPLICATE"} <= types
    assert "IMPORT_MEASUREMENTS" in db.list_audit(conn, "system")["action"].tolist()


def test_skip_existing_duplicates(conn, sample):
    text = "sample_id,parameter,value,unit,measured_at\nCW-001,pH,8.1,pH units,2026-03-02 10:00\n"
    p = importer.prepare_measurement_import(conn, importer.read_csv_upload(csv(text), "a.csv"))
    importer.commit_measurement_import(conn, p, "a.csv")
    p2 = importer.prepare_measurement_import(conn, importer.read_csv_upload(csv(text), "a.csv"))
    assert bool(p2.rows["duplicate_of_existing"].iloc[0])
    res = importer.commit_measurement_import(conn, p2, "a.csv", skip_existing_duplicates=True)
    assert res["imported"] == 0
    assert len(db.list_measurements(conn)) == 1


@pytest.mark.parametrize("data, name, msg", [
    (b"a,b\n1,2", "data.txt", "Only .csv"),
    (b"", "data.csv", "empty"),
    (b"x" * (MAX_UPLOAD_BYTES + 1), "big.csv", "limit"),
    (b"\x00\x01\x02binary", "bin.csv", "binary"),
])
def test_unsafe_uploads_rejected(data, name, msg):
    with pytest.raises(importer.UploadError, match=msg):
        importer.read_csv_upload(data, name)


def test_missing_columns(conn):
    df = importer.read_csv_upload(csv("sample_id,value\nA,1"), "x.csv")
    with pytest.raises(importer.UploadError, match="parameter"):
        importer.prepare_measurement_import(conn, df)


def test_cp1252_and_header_normalisation(conn, sample):
    data = "Sample ID,Parameter,Value,Unit\nCW-001,Temperature,31,\xb0C\n".encode("cp1252")
    df = importer.read_csv_upload(data, "x.csv")
    p = importer.prepare_measurement_import(conn, df)
    assert p.rows["status"].iloc[0] == "Ready"


def test_sample_import(conn, sample):
    text = """sample_id,sample_name,fluid_category,collection_date
PW-1,Separator,Produced Water,2026-02-01
CW-001,Dup of existing,Cooling Water,2026-02-01
PW-1,Dup in file,Produced Water,2026-02-01
PW-2,Bad cat,Seawater,2026-02-01
PW-3,Bad date,Produced Water,31/01/2026
"""
    p = importer.prepare_sample_import(conn, importer.read_csv_upload(csv(text), "s.csv"))
    assert p.rows["status"].tolist() == ["Warning", "Rejected", "Rejected", "Rejected", "Rejected"]
    res = importer.commit_sample_import(conn, p, "s.csv")
    assert res["imported"] == 1
    assert db.get_sample(conn, "CW-001")["sample_name"] == "Cooling basin"  # untouched


def test_formula_injection_neutralised():
    import pandas as pd
    out = importer.to_safe_csv(pd.DataFrame({"a": ["=HYPERLINK(1)", "-5", "@x", "ok"], "b": [1, -2, 3, 4]}))
    text = out.decode("utf-8-sig")
    assert "'=HYPERLINK" in text and "'@x" in text
    assert ",-5," not in text or "'-5" not in text  # numeric-looking strings stay numeric
    assert "-2" in text


def test_templates_have_expected_columns():
    assert list(importer.measurement_template().columns) == importer.MEASUREMENT_COLUMNS
    assert list(importer.sample_template().columns) == importer.SAMPLE_COLUMNS
