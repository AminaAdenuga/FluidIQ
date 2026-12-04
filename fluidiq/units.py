"""Unit and parameter name normalisation and conversion.

Conversions are used only to *compare* values (against limits, other samples,
outlier statistics). Stored measurement values are never rewritten in a
different unit.
"""
from __future__ import annotations

import math
import re

from .config import PARAMETER_ALIASES, PARAMETERS, UNIT_ALIASES


def normalise_parameter(name: str | None) -> str | None:
    """Map a free-text parameter name to a supported parameter, or None."""
    if name is None:
        return None
    text = str(name).strip()
    if text in PARAMETERS:
        return text
    return PARAMETER_ALIASES.get(text.lower())


def normalise_unit(unit: str | None) -> str | None:
    """Map a free-text unit label to its standard spelling. Unknown labels are returned stripped."""
    if unit is None:
        return None
    text = str(unit).strip()
    if not text or text.lower() in {"nan", "none"}:
        return None
    for spec in PARAMETERS.values():
        if text in spec.units:
            return text
    return UNIT_ALIASES.get(text.lower(), text)


def is_known_unit(parameter: str, unit: str | None) -> bool:
    spec = PARAMETERS.get(parameter)
    return bool(spec and unit and unit in spec.units)


def to_canonical(parameter: str, value: float | None, unit: str | None) -> float | None:
    """Convert a value to the parameter's canonical unit. Returns None when not convertible."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    spec = PARAMETERS.get(parameter)
    if spec is None or unit is None:
        return None
    if unit == spec.canonical_unit:
        return float(value)
    if unit in spec.conversions:
        mult, offset = spec.conversions[unit]
        return float(value) * mult + offset
    return None


def from_canonical(parameter: str, value: float | None, unit: str | None) -> float | None:
    """Convert a canonical-unit value into ``unit``. Returns None when not convertible."""
    if value is None:
        return None
    spec = PARAMETERS.get(parameter)
    if spec is None or unit is None:
        return None
    if unit == spec.canonical_unit:
        return float(value)
    if unit in spec.conversions:
        mult, offset = spec.conversions[unit]
        return (float(value) - offset) / mult
    return None


_NUMBER_RE = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")


def parse_numeric(raw: object) -> tuple[float | None, str]:
    """Parse a raw entry into a float.

    Returns (value, status) where status is one of ``ok``, ``missing`` or ``invalid``.
    Thousands separators of the form ``1,234.5`` are accepted; anything else
    (``<5``, ``N/A``, ``abc``) is reported as invalid, never guessed.
    """
    if raw is None:
        return None, "missing"
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        if isinstance(raw, float) and (math.isnan(raw)):
            return None, "missing"
        if isinstance(raw, float) and math.isinf(raw):
            return None, "invalid"
        return float(raw), "ok"
    text = str(raw).strip()
    if text == "" or text.lower() in {"nan", "none", "null"}:
        return None, "missing"
    candidate = text
    if re.fullmatch(r"[+-]?\d{1,3}(,\d{3})+(\.\d+)?", candidate):
        candidate = candidate.replace(",", "")
    if _NUMBER_RE.match(candidate):
        value = float(candidate)
        if math.isinf(value) or math.isnan(value):
            return None, "invalid"
        return value, "ok"
    return None, "invalid"


def format_value(parameter: str, value: float | None) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "—"
    spec = PARAMETERS.get(parameter)
    decimals = spec.decimals if spec else 2
    return f"{value:,.{decimals}f}"
