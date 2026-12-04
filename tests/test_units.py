import pytest

from fluidiq.units import normalise_parameter, normalise_unit, parse_numeric, to_canonical, from_canonical


@pytest.mark.parametrize("raw, expected", [
    ("7.2", (7.2, "ok")), (" 1,234.5 ", (1234.5, "ok")), (5, (5.0, "ok")), ("1e3", (1000.0, "ok")),
    ("", (None, "missing")), (None, (None, "missing")), (float("nan"), (None, "missing")),
    ("<0.5", (None, "invalid")), ("N/A", (None, "invalid")), ("8..1", (None, "invalid")),
    ("12,5", (None, "invalid")), ("inf", (None, "invalid")),
])
def test_parse_numeric(raw, expected):
    assert parse_numeric(raw) == expected


def test_aliases():
    assert normalise_parameter("tds") == "Total Dissolved Solids"
    assert normalise_parameter("PH") == "pH"
    assert normalise_parameter("colour") is None
    assert normalise_unit("kg/m3") == "kg/m³"
    assert normalise_unit("ppm") == "ppm"  # unknown units are kept, not guessed


def test_conversions():
    assert to_canonical("Temperature", 212, "°F") == pytest.approx(100)
    assert to_canonical("Temperature", 300, "K") == pytest.approx(26.85)
    assert to_canonical("Density", 10, "lb/gal") == pytest.approx(1198.26, rel=1e-4)
    assert to_canonical("Chloride", 44, "ppm") is None
    assert from_canonical("Temperature", 100, "°F") == pytest.approx(212)
