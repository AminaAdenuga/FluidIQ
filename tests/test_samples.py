import pytest

from fluidiq import database as db


def test_register_and_retrieve(conn, sample):
    assert sample == "CW-001"  # normalised to upper case
    s = db.get_sample(conn, "cw-001")
    assert s["sample_name"] == "Cooling basin"
    assert s["fluid_category"] == "Cooling Water"
    assert s["collection_date"] == "2026-03-01"
    assert db.list_samples(conn, search="basin")["sample_id"].tolist() == ["CW-001"]
    assert db.list_samples(conn, categories=["Produced Water"]).empty


def test_registration_is_audited(conn, sample):
    a = db.list_audit(conn, "sample", ["CW-001"])
    assert a["action"].tolist() == ["CREATE"]


@pytest.mark.parametrize("dup_id", ["CW-001", "cw-001", "  Cw-001 "])
def test_duplicate_sample_id_rejected(conn, sample, dup_id):
    with pytest.raises(db.DuplicateSampleError):
        db.create_sample(conn, {"sample_id": dup_id, "sample_name": "x", "fluid_category": "Other"})
    assert len(db.list_samples(conn)) == 1
    assert db.get_sample(conn, "CW-001")["sample_name"] == "Cooling basin"  # not overwritten


@pytest.mark.parametrize("data, message", [
    ({"sample_id": "", "sample_name": "x", "fluid_category": "Other"}, "required"),
    ({"sample_id": "A B", "sample_name": "x", "fluid_category": "Other"}, "Sample ID"),
    ({"sample_id": "S-1", "sample_name": "", "fluid_category": "Other"}, "name"),
    ({"sample_id": "S-1", "sample_name": "x", "fluid_category": "Seawater"}, "category"),
    ({"sample_id": "S-1", "sample_name": "x", "fluid_category": "Other",
      "collection_date": "2026-05-02", "analysis_date": "2026-05-01"}, "earlier"),
    ({"sample_id": "S-1", "sample_name": "x", "fluid_category": "Other", "collection_date": "02/05/2026"},
     "valid date"),
])
def test_invalid_sample_input(conn, data, message):
    with pytest.raises(db.InputError, match=message):
        db.create_sample(conn, data)


def test_update_sample_audited(conn, sample):
    changed = db.update_sample(conn, "CW-001", {"collection_location": "Unit 2"}, "Typo", "AN-02")
    assert changed == ["collection_location"]
    a = db.list_audit(conn, "sample", ["CW-001"])
    row = a[a["action"] == "UPDATE"].iloc[0]
    assert (row["original_value"], row["revised_value"], row["reason"]) == ("Unit 1", "Unit 2", "Typo")


def test_update_requires_reason(conn, sample):
    with pytest.raises(db.InputError):
        db.update_sample(conn, "CW-001", {"collection_location": "Unit 2"}, "  ")


def test_incomplete_samples(conn, sample):
    db.create_sample(conn, {"sample_id": "S-2", "sample_name": "x", "fluid_category": "Other"})
    inc = db.incomplete_samples(conn)
    assert inc["sample_id"].tolist() == ["S-2"]
    assert "collection_location" in inc["missing_fields"].iloc[0]


def test_date_filter_does_not_hide_undated_samples(conn):
    from datetime import date
    db.create_sample(conn, {"sample_id": "NODATE-1", "sample_name": "x", "fluid_category": "Other"})
    today = date.today()
    assert "NODATE-1" in db.list_samples(conn, date_from=today, date_to=today)["sample_id"].tolist()
