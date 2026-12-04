"""FluidIQ application entry point.

Run with:  streamlit run app.py
"""
from __future__ import annotations

import logging

import streamlit as st

from fluidiq import ui
from fluidiq.config import APP_NAME

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

st.set_page_config(page_title=APP_NAME, page_icon=":material/water_drop:", layout="wide",
                   initial_sidebar_state="expanded")
ui.apply_style()
ui.get_conn()  # creates the database and schema on first run

PAGES = [
    st.Page("views/overview.py", title="Overview", icon=":material/space_dashboard:", default=True),
    st.Page("views/samples.py", title="Sample Management", icon=":material/science:"),
    st.Page("views/sample_profile.py", title="Sample Profile", icon=":material/description:"),
    st.Page("views/measurements.py", title="Measurement Entry", icon=":material/edit_note:"),
    st.Page("views/validation.py", title="Data Validation", icon=":material/fact_check:"),
    st.Page("views/analysis.py", title="Fluid Analysis", icon=":material/insights:"),
    st.Page("views/limits.py", title="Reference Limits", icon=":material/rule:"),
    st.Page("views/reports.py", title="Reports", icon=":material/picture_as_pdf:"),
    st.Page("views/data_management.py", title="Data Management", icon=":material/database:"),
    st.Page("views/about.py", title="About FluidIQ", icon=":material/info:"),
]

page = st.navigation(PAGES, position="hidden")

ui.sidebar_brand()
with st.sidebar:
    for p in PAGES:
        st.page_link(p)
ui.sidebar_footer()

ui.public_demo_notice()
page.run()
