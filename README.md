# FluidIQ

**Industrial Fluid Properties, Quality Monitoring and Analytics System**

A portfolio prototype by **Aminat Adenuga**. It shows how laboratory and industrial fluid measurements can be recorded, validated, analysed and reported in one traceable workflow.

> **Portfolio prototype.** FluidIQ is not a certified laboratory information management system (LIMS). It is not deployed in any industrial facility and is not affiliated with any company or laboratory. Comparing a value with a configured reference range does **not** show regulatory compliance, safety or suitability for discharge. Qualified people must interpret the results. The bundled dataset is **SYNTHETIC DEMONSTRATION DATA — NOT REAL INDUSTRIAL OR LABORATORY RESULTS.**

---

## 1. Project overview

FluidIQ is a local web application built with Streamlit. It supports a simplified fluid-testing data workflow:

**register sample → record measurements → automated validation → analyst review → compare with configured limits → analyse → report**

It covers fluids common in oilfield chemical services, drilling fluid laboratories, produced-water monitoring, industrial water treatment, process operations and environmental monitoring:

- drilling fluid
- produced water
- process water
- cooling water
- industrial wastewater

## 2. Industrial problem addressed

In many testing environments, results move through paper bench sheets, e-mailed spreadsheets and manual transcription. Several problems follow:

- **Transcription errors** go unnoticed, such as a misplaced decimal point, `8..1`, or a pH of 81.
- **Unit inconsistencies** creep in, such as g/cm³ against kg/m³, mS/cm against µS/cm, or "ppm" entered where mg/L is expected.
- **Duplicates and missing values** distort averages and trends.
- **Corrections are invisible.** Nobody can say what the original value was, who changed it, or why.
- **Reference ranges are applied inconsistently.** Out-of-range results are spotted late, or not at all.

FluidIQ shows a digital alternative. Every entry is stored exactly as received. Questionable data is flagged with a written reason instead of being silently "cleaned". Every correction or review decision is kept in an append-only audit trail.

## 3. Key features

| Module | What it does |
|---|---|
| **A. Executive dashboard** | KPIs computed from the database: samples, measurements, samples awaiting analysis, measurements requiring review, missing or incomplete records, and categories. Charts show weekly throughput, category mix, parameter distribution, sample comparison and open flags. Filters cover date, category, sample, parameter and data origin. |
| **B. Sample management** | Register samples with full metadata. Duplicate IDs are refused by the database itself, case-insensitively. You can search, filter, select a sample to open its profile, and edit details. Every edited field is audited. |
| **C. Measurement entry** | A grid shows the parameters typical for the sample's fluid category, with unit selection. Duplicate and non-numeric warnings appear before saving. CSV import has a preview step that sorts rows into ready, warning and rejected. CSV templates are provided. Edits are audited, and the full measurement history is available. |
| **D. Data validation engine** | Detects missing values, invalid numeric entries (including censored values such as `<0.5`), exact duplicates, conflicting replicates, missing or unrecognised units, non-standard units, physically implausible values, values outside configured limits, robust statistical outliers, parameters not typical for the category, and missing dates. Every flag carries a written reason. The review workflow offers **Confirm / Correct / Retain with explanation / Exclude from analysis (scoped) / Reinstate**. |
| **E. Reference limits** | Each limit records a category, parameter, lower and/or upper limit, unit, reference source, specification and effective date. Limits can be marked as synthetic and can be deactivated. There are five statuses: *Within, Below, Above configured range, Requires review, No reference limit configured*. |
| **F. Fluid analysis** | Trend lines, per-sample comparison bars with ranges, histograms, scatter plots with Pearson and Spearman coefficients (shown only when n ≥ 10), descriptive statistics and a data-completeness matrix. Record counts, missing counts and excluded counts are always shown. |
| **G. Sample profile** | Sample details, measured values (the original entry next to the working value), configured ranges, validation results, comments, correction history and rule-based automated observations, kept separate from the measured values. |
| **H. Reports** | A branded multi-sample PDF technical report with a limitations section, explicitly *not* a certificate of analysis. Also a CSV results table. |
| **I. Data management** | Load and remove demonstration data. Removal is guarded, keeps user data, and requires typing a confirmation. Also sample CSV import, CSV exports with formula-injection protection, templates, integrity checks and a database backup download. |

### Data-integrity principles built into the code

- `measurements.raw_value` holds the entry exactly as typed or uploaded and is **never modified**. The working `value` changes only through an audited edit or correction.
- Unit conversions are used only for comparison. Stored values stay in the unit they were recorded in.
- The `audit_log` table is **append-only**: SQLite triggers abort any `UPDATE` or `DELETE`.
- Validation never deletes or changes data. It only creates, refreshes or clears flags.
- Demonstration data is tagged `is_demo = 1`, uses `DEMO-` sample IDs, and is removed without touching user records.

## 4. Technology stack

| Layer | Technology |
|---|---|
| Language | Python 3.14 (tested on 3.14.0, Windows 11) |
| User interface | Streamlit 1.68 (multipage navigation, data editor, forms) |
| Data handling | pandas 3, NumPy 2 |
| Charts | Plotly 7 |
| Storage | SQLite (Python standard library `sqlite3`) |
| PDF | ReportLab 5 |
| Tests | pytest 9, Streamlit `AppTest` for headless UI tests |

FluidIQ uses no cloud services, external APIs, API keys or AI/ML services. All data stays on the local machine. Streamlit usage statistics are switched off in `.streamlit/config.toml`.

## 5. Application architecture

```
FluidIQ/
├── app.py                    # Entry point: page config, theme, navigation
├── run_fluidiq.bat           # One-click Windows launcher (sets up .venv on first run)
├── requirements.txt
├── pytest.ini
├── .streamlit/config.toml    # Navy/white/teal theme, upload limit, telemetry off
├── fluidiq/                  # Application package (no Streamlit imports except ui.py)
│   ├── config.py             # Parameters, units, plausibility bounds, categories, vocabularies
│   ├── units.py              # Parsing, unit/parameter normalisation and conversion
│   ├── database.py           # SQLite schema, CRUD, audit log, demo removal, integrity checks
│   ├── validation.py         # Validation engine (pure detection) + flag sync + review actions
│   ├── limits.py             # Reference-limit selection and status evaluation
│   ├── analysis.py           # KPIs, descriptive statistics, relationships, observations
│   ├── importer.py           # Safe CSV upload, preview/commit import, templates, safe CSV export
│   ├── reports.py            # PDF (ReportLab) and CSV reports, correction history
│   ├── demo_data.py          # Seeded synthetic demonstration dataset
│   └── ui.py                 # Shared Streamlit styling, page chrome, chart template, filters
├── views/                    # One file per page (Streamlit multipage)
│   ├── overview.py  samples.py  sample_profile.py  measurements.py  validation.py
│   ├── analysis.py  limits.py   reports.py         data_management.py  about.py
├── templates/                # Blank CSV templates and units reference
├── data/                     # SQLite database (created on first run, git-ignored)
├── docs/screenshots/         # Screenshots used in this README
└── tests/                    # pytest suite (unit, integration and headless UI tests)
```

The domain logic (`config`, `units`, `database`, `validation`, `limits`, `analysis`, `importer`, `reports`, `demo_data`) does not depend on Streamlit. It can be tested directly, or reused behind a different interface or an API.

## 6. Database structure

| Table | Purpose | Key constraints |
|---|---|---|
| `samples` | One row per registered sample | `sample_id` PK (case-insensitive, so duplicates are impossible); category `CHECK`; `is_demo`; `created_at`/`updated_at` |
| `measurements` | One row per recorded result | FK → `samples` (`ON DELETE RESTRICT`, so measurements are never orphaned); parameter `CHECK`; `raw_value` (verbatim) and `value` (working); `unit`/`raw_unit`; `source` (manual/csv/demo); `review_status`; `excluded_scope` |
| `reference_limits` | User-configured ranges | Category and parameter `CHECK`; at least one limit; `lower ≤ upper`; `reference_source` required; `effective_date`; `is_synthetic`; `active` |
| `validation_flags` | Flags raised by the engine | FK → `measurements` (`ON DELETE CASCADE`); severity and status `CHECK`; `reason`; `resolution`; `superseded` (set when the value later changes) |
| `audit_log` | Append-only change history | Original value, revised value, reason, timestamp, user. `UPDATE`/`DELETE` blocked by triggers |
| `app_meta` | Schema version | |

## 7. Installation (Windows 11)

Prerequisite: Python 3.12 or later (developed and tested with **Python 3.14.0**).

```powershell
cd C:\Users\<you>\OneDrive\Desktop\FluidIQ
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## 8. Running the application

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py
```

Then open http://localhost:8501. Alternatively, double-click **`run_fluidiq.bat`**. It creates the virtual environment on first run and then starts the app.

The database is created at `data/fluidiq.db` on first launch, and records persist between restarts. To use a different database file, set the environment variable `FLUIDIQ_DB_PATH` (the tests use this). No other configuration is needed, so there is no `.env` file.

## 9. Demonstration workflow (about 10 minutes)

1. **Data Management → Demonstration data → Load demonstration data.** This loads 32 synthetic samples, about 190 measurements and 19 synthetic limits.
2. **Overview.** Walk through the KPIs, then filter to *Cooling Water* and change the parameter to *Chloride*. Every number changes, because nothing is hard-coded.
3. **Data Validation.** Show the open flags and their written reasons. Select the `DEMO-WW-003` pH 15.2 row. Choose **Correct**, enter `5.2` and the reason "Transcription error confirmed against bench sheet", then record the decision. Open the **Audit trail** tab to show the original value, revised value, reason and timestamp.
4. Choose a statistical-outlier flag, such as `DEMO-PW-006` Temperature. Choose **Retain with explanation** and explain that the outlier rule is a screen, not a verdict.
5. **Sample Management → Register sample.** Register `CW-2026-001` as *Cooling Water*. Try registering it again to show that the duplicate is refused.
6. **Measurement Entry.** Enter results for the new sample. Try `<0.5` for turbidity to show the deliberate-entry acknowledgement. Then try the **CSV import** preview with the template.
7. **Reference Limits → Status overview.** Explain the descriptive status wording and the "SYNTHETIC DEMO" label.
8. **Fluid Analysis.** Show trends by collection location, and the *Relationships* tab with Conductivity against Total Dissolved Solids. Point out the n ≥ 10 rule and the "no causal relationship" note.
9. **Sample Profile → DEMO-CW-004.** Show measured values next to the automated observations and the correction history.
10. **Reports.** Generate the PDF for `DEMO-CW-004` and the corrected `DEMO-WW-003`. Point out the limitations section.
11. Restart the app to show that records persist. Then use **Remove demonstration data** to show that your own sample remains.

## 10. Screenshots

Screenshots are stored in `docs/screenshots/`. They were taken from the synthetic demonstration dataset.

| | |
|---|---|
| ![Overview](docs/screenshots/01_overview.png) Overview dashboard | ![Validation](docs/screenshots/02_validation.png) Data validation and review |
| ![Analysis](docs/screenshots/03_analysis.png) Fluid analysis | ![Profile](docs/screenshots/04_sample_profile.png) Sample profile |
| ![Limits](docs/screenshots/05_limits.png) Reference limits | ![Report](docs/screenshots/06_pdf_report.png) PDF report (page 1) |

## 11. Testing

```powershell
.\.venv\Scripts\python.exe -m pytest
```

The suite has **115 tests**:

| Area | File |
|---|---|
| Sample registration, duplicate IDs, input validation, audited edits | `tests/test_samples.py` |
| Measurement storage, verbatim raw values, conversions, exclusions, **database relationships** (FK restrict and cascade, CHECK constraints) | `tests/test_measurements.py` |
| Number parsing, aliases, unit conversion | `tests/test_units.py` |
| Missing, invalid, implausible, duplicate, unit, applicability, outlier and limit detection; review actions (confirm, correct, retain, exclude, reinstate) | `tests/test_validation.py` |
| Limit statuses, effective-date selection, unit conversion, input validation, deactivation | `tests/test_limits.py` |
| Append-only audit log, audit fields | `tests/test_audit.py` |
| CSV import preview and commit, duplicate skipping, unsafe uploads, encodings, sample import, formula-injection protection | `tests/test_importer.py` |
| PDF and CSV report generation, correction history | `tests/test_reports.py` |
| Demo dataset contents, demo removal protecting user data, persistence across connections, KPIs, statistics, correlation sample-size guard | `tests/test_demo_and_analysis.py` |
| Every page renders with demo data and with an empty database; sample registration and demo loading through the UI; public-demo seeding and protection | `tests/test_ui_smoke.py` |

## Deployment (free public demo)

FluidIQ can be hosted for free on **Streamlit Community Cloud**:

1. Push this repository to GitHub.
2. Sign in at https://share.streamlit.io with your GitHub account.
3. Choose **Create app**, then **Deploy a public app from GitHub**. Select the repository, set the branch to `main` and the main file to `app.py`. Under *Advanced settings*, choose Python 3.12 or later.
4. Deploy. The first build takes a few minutes.

**Public demo mode** switches on automatically on Streamlit Community Cloud. You can also set the environment variable `FLUIDIQ_PUBLIC_DEMO=1`, or set it to `0` to force it off. In this mode:

- an empty database is seeded with the synthetic demonstration dataset;
- every page shows a notice that data is shared between visitors and resets on restart, and that no real or confidential data should be entered;
- removing the demonstration data is disabled, so the demo stays available to all visitors.

Hosted storage on Streamlit Community Cloud is temporary. The SQLite database is recreated whenever the app restarts or wakes from sleep. The hosted version is therefore a demonstration only. For persistent records, run FluidIQ locally.

## 12. Limitations

- **Not a certified system.** There is no user authentication, electronic signatures, role-based access or 21 CFR Part 11 / ISO 17025-style controls. Analyst and reviewer IDs are free text.
- **Single-user, local.** SQLite suits one user on one machine. It is not designed for concurrent multi-user access over a network.
- **Limits are user-supplied.** FluidIQ ships no official limits. The demonstration limits are synthetic. Range statuses are descriptive, not compliance determinations.
- **Plausibility bounds are broad screening ranges** chosen for the fluid types in scope. They are not specifications.
- **Outlier screening** uses a robust modified z-score within each category and parameter, and only runs once 8 or more values exist. It is a screening aid; flagged values may be correct.
- **Unit conversion** covers common unit pairs. Units that cannot be converted exactly, such as ppm against mg/L for brines, or FNU against NTU, are deliberately flagged rather than assumed equal.
- **No measurement uncertainty, detection limits or QC samples** (blanks, spikes, duplicates) are modelled. Censored values such as `<0.5` are stored and flagged, not interpreted.
- **Automated observations are rule-based** text summaries. FluidIQ does not use AI or machine learning.
- **Times are local machine time.** Time zones are not handled.

## 13. Future improvements

- User accounts with roles (analyst, reviewer, administrator) and electronic sign-off for review decisions.
- QC sample tracking (blanks, duplicates, certified reference materials) and control charts.
- Method and instrument registers, calibration records, detection and reporting limits with censored-data handling.
- Measurement uncertainty and significant-figure rules per method.
- Chain-of-custody records and sample container and preservation tracking.
- PostgreSQL backend and a REST API for multi-user deployment.
- Excel import, instrument file parsers and scheduled report distribution.

---

*Developed by Aminat Adenuga as a portfolio project. Licence: none chosen yet. All rights reserved until a licence is added.*
