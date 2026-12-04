"""Module H — PDF and CSV report generation."""
from __future__ import annotations

from datetime import datetime

import streamlit as st

from fluidiq import database as db, reports, ui

conn = ui.get_conn()
ui.page_header("Reports", "Generate technical data reports (PDF) and result tables (CSV) for selected samples.")
ui.synthetic_banner(conn)

samples = db.list_samples(conn)
if samples.empty:
    ui.empty_state("No samples registered yet.")
    st.stop()

labels = dict(zip(samples["sample_id"], samples.apply(ui.sample_label, axis=1)))
c1, c2 = st.columns([3, 1])
pre = st.session_state.get("profile_sample")
selected = c1.multiselect("Samples to include", samples["sample_id"].tolist(),
                          default=[pre] if pre in labels else None, format_func=labels.get,
                          placeholder="Choose one or more samples")
prepared_by = c2.text_input("Prepared by (optional)")

ui.note("Each PDF contains FluidIQ branding, sample identification and details, measurement results with "
        "units, configured reference ranges (marked when synthetic), range status, validation flags and "
        "resolutions, automated observations, comments, correction history, the generation date and a "
        "limitations statement. It is a technical data summary — not a certified laboratory certificate "
        "of analysis. Measurements excluded from 'Reports' or 'All analyses' after review are listed but "
        "not tabulated.")

if not selected:
    st.info("Select at least one sample.")
    st.stop()

sel = samples[samples["sample_id"].isin(selected)]
st.dataframe(sel[["sample_id", "sample_name", "fluid_category", "collection_date", "n_measurements",
                  "open_flags"]].rename(columns={"sample_id": "Sample ID", "sample_name": "Name",
                                                 "fluid_category": "Category", "collection_date": "Collected",
                                                 "n_measurements": "Results", "open_flags": "Open flags"}),
             hide_index=True, width="stretch")
if (sel["open_flags"] > 0).any():
    st.warning("Some selected samples have open validation flags. They will be listed in the report as open; "
               "consider reviewing them first on the Data Validation page.")

stamp = datetime.now().strftime("%Y%m%d_%H%M")
name = selected[0] if len(selected) == 1 else f"{len(selected)}_samples"
c1, c2 = st.columns(2)
with c1:
    ui.section("PDF technical report")
    if st.button("Generate PDF report", type="primary"):
        try:
            with st.spinner("Building PDF…"):
                st.session_state["pdf_bytes"] = reports.build_sample_report_pdf(conn, selected, prepared_by or None)
                st.session_state["pdf_name"] = f"FluidIQ_report_{name}_{stamp}.pdf"
        except db.FluidIQError as exc:
            ui.show_error(exc)
    if st.session_state.get("pdf_bytes"):
        st.download_button("Download PDF", st.session_state["pdf_bytes"], st.session_state["pdf_name"],
                           "application/pdf")
        st.caption(f"Ready: {st.session_state['pdf_name']} ({len(st.session_state['pdf_bytes']) / 1024:.0f} KB)")
with c2:
    ui.section("CSV results table")
    st.download_button("Download CSV results", reports.sample_results_csv(conn, selected),
                       f"FluidIQ_results_{name}_{stamp}.csv", "text/csv")
    st.caption("One row per measurement with the original entry, working value, unit, configured range, "
               "range status and review status.")
