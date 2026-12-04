"""Central configuration for FluidIQ.

Everything that encodes domain knowledge (parameters, units, plausibility
bounds, category applicability) lives here so that it is defined once and
reused by the database layer, validation engine, analysis and UI.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

APP_NAME = "FluidIQ"
APP_FULL_NAME = "Industrial Fluid Properties, Quality Monitoring and Analytics System"
APP_VERSION = "1.0.0"
DEVELOPER = "Aminat Adenuga"

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
TEMPLATE_DIR = PROJECT_ROOT / "templates"


def get_db_path() -> Path:
    """Return the SQLite database path. FLUIDIQ_DB_PATH overrides the default (used by tests)."""
    override = os.environ.get("FLUIDIQ_DB_PATH")
    return Path(override) if override else DATA_DIR / "fluidiq.db"


def is_public_demo() -> bool:
    """True when running as a shared public demo (e.g. Streamlit Community Cloud).

    Enabled by FLUIDIQ_PUBLIC_DEMO=1, or detected automatically on Streamlit
    Community Cloud, whose apps are checked out under /mount/src.
    FLUIDIQ_PUBLIC_DEMO=0 forces it off.
    """
    flag = os.environ.get("FLUIDIQ_PUBLIC_DEMO", "").strip().lower()
    if flag in {"0", "false", "no"}:
        return False
    return flag in {"1", "true", "yes"} or Path("/mount/src").exists()


PUBLIC_DEMO_NOTICE = (
    "Public demonstration instance: data entered here is visible to and editable by every "
    "visitor, and the database resets whenever the app restarts. Do not enter real, "
    "confidential or personal data."
)

SYNTHETIC_LABEL = "SYNTHETIC DEMONSTRATION DATA — NOT REAL INDUSTRIAL OR LABORATORY RESULTS."
DEMO_PREFIX = "DEMO-"

PROTOTYPE_DISCLAIMER = (
    "FluidIQ is a portfolio prototype. It is not a certified laboratory information "
    "management system, and comparisons against configured reference limits do not "
    "establish regulatory compliance, safety or suitability for discharge. Results "
    "must be interpreted by qualified laboratory or engineering personnel."
)

# --------------------------------------------------------------------------
# Fluid categories
# --------------------------------------------------------------------------
FLUID_CATEGORIES: list[str] = [
    "Drilling Fluid",
    "Produced Water",
    "Process Water",
    "Cooling Water",
    "Industrial Wastewater",
    "Other",
]

# Fixed colour per category (colour follows the entity, never its rank).
# Order taken from a validated categorical palette (slots 1-6).
CATEGORY_COLOURS: dict[str, str] = {
    "Drilling Fluid": "#257de0",
    "Produced Water": "#f47230",
    "Process Water": "#00b894",
    "Cooling Water": "#f2a600",
    "Industrial Wastewater": "#ee7fac",
    "Other": "#008a17",
}

# --------------------------------------------------------------------------
# Parameters and units
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class ParameterSpec:
    name: str
    canonical_unit: str
    # Alternative unit -> (multiplier, offset) such that canonical = value * m + offset
    conversions: dict[str, tuple[float, float]] = field(default_factory=dict)
    plausible_min: float | None = None
    plausible_max: float | None = None
    plausibility_basis: str = ""
    decimals: int = 2

    @property
    def units(self) -> list[str]:
        return [self.canonical_unit, *[u for u in self.conversions if u != self.canonical_unit]]


PARAMETERS: dict[str, ParameterSpec] = {
    "pH": ParameterSpec(
        "pH", "pH units",
        plausible_min=0.0, plausible_max=14.0,
        plausibility_basis="Aqueous pH measured with glass electrodes is practically bounded to 0–14.",
        decimals=2,
    ),
    "Density": ParameterSpec(
        "Density", "kg/m³",
        conversions={"g/cm³": (1000.0, 0.0), "g/mL": (1000.0, 0.0), "lb/gal": (119.826427, 0.0)},
        plausible_min=500.0, plausible_max=3000.0,
        plausibility_basis=(
            "Water-based and oil-based fluids in scope fall well inside 500–3000 kg/m³ "
            "(water ≈ 1000 kg/m³; heavily weighted drilling fluids ≈ 2400 kg/m³)."
        ),
        decimals=1,
    ),
    "Viscosity": ParameterSpec(
        "Viscosity", "mPa·s",
        conversions={"cP": (1.0, 0.0), "Pa·s": (1000.0, 0.0)},
        plausible_min=0.1, plausible_max=100000.0,
        plausibility_basis=(
            "Liquid viscosities below 0.1 mPa·s are not physically realistic for these fluids "
            "(water ≈ 1 mPa·s at 20 °C); above 100 000 mPa·s exceeds typical instrument ranges."
        ),
        decimals=1,
    ),
    "Conductivity": ParameterSpec(
        "Conductivity", "µS/cm",
        conversions={"mS/cm": (1000.0, 0.0), "S/m": (10000.0, 0.0)},
        plausible_min=0.0, plausible_max=300000.0,
        plausibility_basis=(
            "Conductivity cannot be negative; saturated brines reach roughly 250 000 µS/cm."
        ),
        decimals=0,
    ),
    "Turbidity": ParameterSpec(
        "Turbidity", "NTU",
        plausible_min=0.0, plausible_max=10000.0,
        plausibility_basis=(
            "Turbidity cannot be negative; values above 10 000 NTU exceed nephelometric "
            "instrument ranges without dilution."
        ),
        decimals=1,
    ),
    "Chloride": ParameterSpec(
        "Chloride", "mg/L",
        conversions={"g/L": (1000.0, 0.0)},
        plausible_min=0.0, plausible_max=300000.0,
        plausibility_basis=(
            "Concentrations cannot be negative; chloride above 300 000 mg/L exceeds "
            "the solubility of common chloride brines."
        ),
        decimals=0,
    ),
    "Temperature": ParameterSpec(
        "Temperature", "°C",
        conversions={"°F": (5.0 / 9.0, -32.0 * 5.0 / 9.0), "K": (1.0, -273.15)},
        plausible_min=-10.0, plausible_max=200.0,
        plausibility_basis=(
            "Sample/measurement temperatures for liquid samples handled at surface are "
            "expected between −10 °C and 200 °C."
        ),
        decimals=1,
    ),
    "Total Dissolved Solids": ParameterSpec(
        "Total Dissolved Solids", "mg/L",
        conversions={"g/L": (1000.0, 0.0)},
        plausible_min=0.0, plausible_max=400000.0,
        plausibility_basis=(
            "TDS cannot be negative; values above 400 000 mg/L exceed saturation of "
            "common brines."
        ),
        decimals=0,
    ),
}

PARAMETER_NAMES: list[str] = list(PARAMETERS)

# Accepted spellings when reading CSV files or user input.
PARAMETER_ALIASES: dict[str, str] = {
    "ph": "pH",
    "density": "Density",
    "mud weight": "Density",
    "viscosity": "Viscosity",
    "conductivity": "Conductivity",
    "ec": "Conductivity",
    "electrical conductivity": "Conductivity",
    "turbidity": "Turbidity",
    "chloride": "Chloride",
    "cl": "Chloride",
    "cl-": "Chloride",
    "temperature": "Temperature",
    "temp": "Temperature",
    "total dissolved solids": "Total Dissolved Solids",
    "tds": "Total Dissolved Solids",
}

UNIT_ALIASES: dict[str, str] = {
    "ph": "pH units",
    "ph units": "pH units",
    "ph unit": "pH units",
    "-": "pH units",
    "kg/m3": "kg/m³",
    "kg/m³": "kg/m³",
    "kg m-3": "kg/m³",
    "g/cm3": "g/cm³",
    "g/cm³": "g/cm³",
    "g/cc": "g/cm³",
    "g/ml": "g/mL",
    "sg": "g/cm³",
    "ppg": "lb/gal",
    "lb/gal": "lb/gal",
    "mpa.s": "mPa·s",
    "mpa·s": "mPa·s",
    "mpas": "mPa·s",
    "mpa s": "mPa·s",
    "cp": "cP",
    "pa.s": "Pa·s",
    "pa·s": "Pa·s",
    "us/cm": "µS/cm",
    "µs/cm": "µS/cm",
    "μs/cm": "µS/cm",  # Greek mu
    "ms/cm": "mS/cm",
    "s/m": "S/m",
    "ntu": "NTU",
    "mg/l": "mg/L",
    "g/l": "g/L",
    "°c": "°C",
    "degc": "°C",
    "c": "°C",
    "deg c": "°C",
    "°f": "°F",
    "degf": "°F",
    "f": "°F",
    "k": "K",
}

# Parameters typically measured per category. Entering a parameter outside
# this set is allowed but produces a low-severity "verify applicability" flag.
APPLICABLE_PARAMETERS: dict[str, list[str]] = {
    "Drilling Fluid": ["pH", "Density", "Viscosity", "Chloride", "Temperature", "Conductivity"],
    "Produced Water": ["pH", "Density", "Conductivity", "Turbidity", "Chloride", "Temperature",
                       "Total Dissolved Solids"],
    "Process Water": ["pH", "Conductivity", "Turbidity", "Chloride", "Temperature",
                      "Total Dissolved Solids"],
    "Cooling Water": ["pH", "Conductivity", "Turbidity", "Chloride", "Temperature",
                      "Total Dissolved Solids"],
    "Industrial Wastewater": ["pH", "Conductivity", "Turbidity", "Chloride", "Temperature",
                              "Total Dissolved Solids"],
    "Other": list(PARAMETERS),
}

# --------------------------------------------------------------------------
# Validation and review vocabulary
# --------------------------------------------------------------------------
SEVERITIES = ["High", "Medium", "Low"]

FLAG_TYPES: dict[str, str] = {
    "MISSING_VALUE": "Missing value",
    "INVALID_NUMERIC": "Invalid numeric entry",
    "DUPLICATE": "Duplicate measurement",
    "POSSIBLE_DUPLICATE": "Conflicting replicate",
    "UNIT_UNRECOGNISED": "Inconsistent / unrecognised unit",
    "UNIT_NONCANONICAL": "Non-standard unit",
    "IMPLAUSIBLE": "Physically implausible value",
    "ABOVE_LIMIT": "Above configured limit",
    "BELOW_LIMIT": "Below configured limit",
    "STAT_OUTLIER": "Statistical outlier",
    "NOT_APPLICABLE": "Parameter not typical for category",
    "MISSING_DATE": "Missing measurement date",
}

REVIEW_STATUSES = ["Unreviewed", "Confirmed", "Corrected", "Retained", "Excluded"]

EXCLUSION_SCOPES = [
    "All analyses",
    "Fluid Analysis workspace",
    "Dashboard statistics",
    "Reports",
]

LIMIT_STATUSES = [
    "Within configured range",
    "Below configured range",
    "Above configured range",
    "Requires review",
    "No reference limit configured",
]

# Statistical outlier settings (robust modified z-score, Iglewicz & Hoaglin 1993)
OUTLIER_MIN_N = 8
OUTLIER_Z_THRESHOLD = 3.5

# Correlation reporting threshold
CORRELATION_MIN_PAIRS = 10

# Upload safety
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_UPLOAD_ROWS = 20000

SAMPLE_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_\-./]{1,39}$"

# Sample fields considered required for a "complete" sample record.
SAMPLE_REQUIRED_FIELDS = [
    "sample_name", "fluid_category", "sample_source", "collection_location",
    "collection_date", "analyst_id",
]
