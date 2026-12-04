"""Module I — Data management: demo data, imports, exports, templates, integrity."""
from __future__ import annotations

from datetime import datetime

import pandas as pd
import streamlit as st

from fluidiq import database as db, demo_data, importer, reports, ui
from fluidiq.config import FLUID_CATEGORIES, SYNTHETIC_LABEL, get_db_path, is_public_demo

conn = ui.get_conn()
ui.page_header("Data Management", "Demonstration data, bulk import and export, templates and database integrity.")
ui.synthetic_banner(conn)

tab_demo, tab_imp, tab_exp, tab_tpl, tab_int = st.tabs(
    ["Demonstration data", "Import samples", "Export data", "Templates", "Integrity checks"])

# ---------------------------------------------------------------- demo
with tab_demo:
    st.markdown(f"**{SYNTHETIC_LABEL}**")
    st.markdown(
        "The demonstration dataset contains 32 samples across five fluid categories with illustrative "
        "measurements, deliberately injected data-quality problems (missing and non-numeric values, "
        "duplicates, unit issues, implausible values, outliers) and synthetic reference limits. It uses "
        "generic placeholder site names and does not represent any real facility, company or laboratory. "
        "Demonstration records are tagged in the database and their sample IDs start with `DEMO-`.")
    if msg := st.session_state.pop("demo_msg", None):
        st.success(msg)
    present = db.demo_data_present(conn)
    c1, c2 = st.columns(2)
    with c1, st.container(border=True):
        st.markdown("**Load demonstration data**")
        if present:
            st.caption("Demonstration data is already loaded.")
        if st.button("Load demonstration data", type="primary", disabled=present):
            try:
                with st.spinner("Generating synthetic dataset…"):
                    res = demo_data.load_demo_data(conn)
                st.session_state["demo_msg"] = (f"Loaded {res['samples']} samples, {res['measurements']} "
                                                f"measurements and {res['limits']} synthetic limits.")
                st.rerun()
            except db.FluidIQError as exc:
                ui.show_error(exc)
    with c2, st.container(border=True):
        st.markdown("**Remove demonstration data**")
        st.caption("Deletes only records tagged as demonstration data. Your own samples, measurements and limits "
                   "are untouched. A demo sample to which you added your own measurements is kept. The audit "
                   "log is preserved.")
        public = is_public_demo()
        if public:
            st.info("Disabled on the shared public demo so the dataset stays available to every visitor. "
                    "Run FluidIQ locally to try this feature.")
        confirm = st.text_input("Type REMOVE DEMO to confirm", key="rm_confirm", disabled=not present or public)
        if st.button("Remove demonstration data",
                     disabled=public or not present or confirm.strip() != "REMOVE DEMO"):
            try:
                res = db.remove_demo_data(conn)
                txt = (f"Removed {res['samples']} demo samples, {res['measurements']} demo measurements and "
                       f"{res['limits']} demo limits.")
                if res["protected"]:
                    txt += f" Kept demo samples containing your data: {', '.join(res['protected'])}."
                st.session_state["demo_msg"] = txt
                st.rerun()
            except db.FluidIQError as exc:
                ui.show_error(exc)

# ---------------------------------------------------------------- import samples
with tab_imp:
    st.download_button("Download sample CSV template", importer.to_safe_csv(importer.sample_template()),
                       "fluidiq_sample_template.csv", "text/csv")
    ui.note("Required columns: sample_id, sample_name, fluid_category ("
            + ", ".join(FLUID_CATEGORIES) + "). Optional: sample_source, collection_location, collection_date, "
            "collection_time, analysis_date, description, analyst_id, comments. Rows with an ID that is already "
            "registered (or repeated in the file) are rejected — existing samples are never overwritten. "
            "Measurements are imported on the Measurement Entry page.")
    up = st.file_uploader("Upload sample CSV", type=["csv"], key="sample_upload")
    if up is not None:
        try:
            raw = importer.read_csv_upload(up.getvalue(), up.name)
            preview = importer.prepare_sample_import(conn, raw)
            m1, m2, m3 = st.columns(3)
            m1.metric("Rows", len(preview.rows))
            m2.metric("Ready", preview.ready)
            m3.metric("Rejected", preview.rejected)
            st.dataframe(preview.rows, hide_index=True, width="stretch", height=300)
            who = st.text_input("Imported by", key="s_imp_who")
            if st.button("Import accepted samples", type="primary", disabled=preview.ready == 0):
                res = importer.commit_sample_import(conn, preview, up.name, who or None)
                st.success(f"Imported {res['imported']} sample(s); {res['rejected']} rejected.")
        except db.FluidIQError as exc:
            ui.show_error(exc)

# ---------------------------------------------------------------- export
with tab_exp:
    c1, c2, c3 = st.columns(3)
    cats = c1.multiselect("Fluid category", FLUID_CATEGORIES, placeholder="All", key="x_cat")
    d_min, d_max = ui.data_bounds(conn)
    with c2:
        d_from, d_to = ui.date_range_filter("x_dates", d_min, d_max, "Measurement date")
    with c3:
        origin = ui.origin_filter("x_origin")
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    meas = db.list_measurements(conn, categories=cats, date_from=d_from, date_to=d_to, data_origin=origin)
    samp = db.list_samples(conn, categories=cats, data_origin=origin)
    lims = db.list_reference_limits(conn)
    flags = db.list_flags(conn, status=None, include_superseded=True)
    audit = db.list_audit(conn)
    st.caption("Exports are UTF-8 CSV files. Text cells beginning with =, +, - or @ are prefixed with an "
               "apostrophe to prevent spreadsheet formula injection. Demonstration rows carry a data_notice column.")
    rows = [
        ("Measurements (filtered)", meas.drop(columns=["measured_date"]), "measurements"),
        ("Samples (filtered)", samp, "samples"),
        ("Reference limits", lims, "reference_limits"),
        ("Validation flags (all statuses)", flags, "validation_flags"),
        ("Audit log", audit, "audit_log"),
    ]
    for label, df, fname in rows:
        a, b = st.columns([3, 1])
        a.markdown(f"**{label}** — {len(df)} rows")
        b.download_button("Download CSV", reports.measurements_export_csv(df) if "is_demo" in df
                          else importer.to_safe_csv(df), f"fluidiq_{fname}_{stamp}.csv", "text/csv",
                          key=f"dl_{fname}", width="stretch")
    st.divider()
    a, b = st.columns([3, 1])
    a.markdown("**Full database backup** — a copy of the SQLite file for safekeeping.")
    conn.execute("PRAGMA wal_checkpoint(FULL)")
    path = get_db_path()
    b.download_button("Download backup", path.read_bytes(), f"fluidiq_backup_{stamp}.db",
                      "application/octet-stream", width="stretch")

# ---------------------------------------------------------------- templates
with tab_tpl:
    st.markdown("Blank templates with one illustrative example row each (delete the example before importing).")
    c1, c2, c3 = st.columns(3)
    c1.download_button("Sample template", importer.to_safe_csv(importer.sample_template()),
                       "fluidiq_sample_template.csv", "text/csv", width="stretch")
    c2.download_button("Measurement template", importer.to_safe_csv(importer.measurement_template()),
                       "fluidiq_measurement_template.csv", "text/csv", width="stretch")
    c3.download_button("Units reference", importer.to_safe_csv(importer.units_reference()),
                       "fluidiq_units_reference.csv", "text/csv", width="stretch")
    st.dataframe(importer.units_reference(), hide_index=True, width="stretch")

# ---------------------------------------------------------------- integrity
with tab_int:
    counts = db.table_counts(conn)
    cols = st.columns(5)
    for col, (k, v) in zip(cols, counts.items()):
        with col:
            ui.kpi(k.replace("_", " ").title(), v)
    st.write("")
    res = pd.DataFrame(db.integrity_report(conn))
    st.dataframe(res, hide_index=True, width="stretch")
    st.caption("'Attention' items are data-quality observations, not database faults, unless they concern "
               "structural integrity, relationships or audit protection.")
    st.caption(f"Database file: {get_db_path()}")
