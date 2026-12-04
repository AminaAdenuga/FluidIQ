"""About FluidIQ."""
from __future__ import annotations

import streamlit as st

from fluidiq import ui
from fluidiq.config import APP_FULL_NAME, APP_VERSION, DEVELOPER, PROTOTYPE_DISCLAIMER, SYNTHETIC_LABEL

ui.page_header("About FluidIQ", APP_FULL_NAME)

c1, c2 = st.columns([1.6, 1])
with c1:
    st.markdown(f"""
### Purpose
FluidIQ demonstrates how laboratory and industrial fluid measurements can be digitally **recorded,
organised, validated, analysed and communicated** in one traceable workflow. It was built as a portfolio
project by **{DEVELOPER}**, combining industrial chemistry knowledge with data analysis and software
development.

### The problem it addresses
In many fluid-testing settings — drilling fluid laboratories, produced-water and process-water monitoring,
cooling-water treatment and effluent monitoring — results still travel through paper bench sheets and
loosely controlled spreadsheets. That makes it hard to spot transcription errors, unit mix-ups and
duplicates, to know which values have been checked, and to prove what was changed, when and why.

### What FluidIQ does
- **Sample register** with unique IDs, collection and analysis metadata.
- **Measurement capture** by manual entry or CSV upload, storing every entry exactly as received.
- **Validation engine** that flags missing, non-numeric, duplicate, implausible, out-of-range and
  statistically unusual values — with a written reason for each flag.
- **Review workflow** (confirm, correct, retain, exclude) backed by an append-only audit trail.
- **Configurable reference limits** with effective dates and source attribution.
- **Analysis workspace** for trends, comparisons, distributions and relationships, reporting sample sizes.
- **PDF and CSV reports** suitable as technical data summaries.

### Technology
Python · Streamlit · pandas · NumPy · Plotly · SQLite · ReportLab · pytest. Everything runs locally;
no data leaves the machine and no external APIs or AI services are used.
""")
with c2:
    st.markdown('<div class="fiq-card"><h4>Important limitations</h4></div>', unsafe_allow_html=True)
    st.warning(PROTOTYPE_DISCLAIMER)
    st.info("FluidIQ does not use artificial intelligence or machine learning. Outlier screening uses a "
            "documented robust statistical rule (modified z-score), and automated observations are "
            "rule-based summaries of the recorded values.")
    st.info(f"The bundled demonstration dataset is labelled: {SYNTHETIC_LABEL} Its reference limits are "
            "synthetic and are not regulatory, contractual or certified values.")
    st.markdown(f"""
**Version:** {APP_VERSION}
**Developer:** {DEVELOPER}
**Status:** Portfolio prototype — not deployed in any industrial facility, not certified, and
not affiliated with any company or laboratory.
""")
