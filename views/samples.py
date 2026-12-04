"""Module B — Sample registration, search, filtering and editing."""
from __future__ import annotations

from datetime import date

import pandas as pd
import streamlit as st

from fluidiq import database as db, ui
from fluidiq.config import APPLICABLE_PARAMETERS, FLUID_CATEGORIES

conn = ui.get_conn()
ui.page_header("Sample Management",
               "Register fluid samples, search the sample register and maintain sample details.")
ui.synthetic_banner(conn)

tab_reg, tab_list, tab_edit = st.tabs(["Register sample", "Sample register", "Edit sample"])

# ---------------------------------------------------------------- register
with tab_reg:
    if msg := st.session_state.pop("sample_registered", None):
        st.success(msg)
    with st.form("register_sample", clear_on_submit=False, border=True):
        c1, c2, c3 = st.columns(3)
        sample_id = c1.text_input("Sample ID *", placeholder="e.g. CW-2026-014", max_chars=40,
                                  help="Unique identifier. Stored in upper case; cannot be changed later.")
        sample_name = c2.text_input("Sample name *", placeholder="e.g. Cooling tower basin — weekly")
        category = c3.selectbox("Fluid category *", FLUID_CATEGORIES)
        c1, c2, c3 = st.columns(3)
        source = c1.text_input("Sample source", placeholder="e.g. Cooling tower basin")
        location = c2.text_input("Collection location", placeholder="e.g. Unit 2, sample point SP-4")
        analyst = c3.text_input("Analyst identifier", placeholder="e.g. AN-01")
        c1, c2, c3 = st.columns(3)
        cdate = c1.date_input("Collection date", value=date.today(), format="YYYY-MM-DD")
        ctime = c2.time_input("Collection time", value=None, step=300)
        adate = c3.date_input("Analysis date", value=None, format="YYYY-MM-DD",
                              help="Leave blank if analysis has not started.")
        description = st.text_area("Sample description", height=70)
        comments = st.text_area("Comments", height=70)
        submitted = st.form_submit_button("Register sample", type="primary")
    if submitted:
        try:
            sid = db.create_sample(conn, {
                "sample_id": sample_id, "sample_name": sample_name, "fluid_category": category,
                "sample_source": source, "collection_location": location, "collection_date": cdate,
                "collection_time": ctime, "analysis_date": adate, "description": description,
                "analyst_id": analyst, "comments": comments,
            }, performed_by=analyst or None)
            st.session_state["sample_registered"] = (
                f"Sample {sid} registered. Typical parameters for {category}: "
                f"{', '.join(APPLICABLE_PARAMETERS[category])}.")
            st.session_state["last_registered"] = sid
            st.rerun()
        except db.DuplicateSampleError as exc:
            st.error(f"{exc} Choose a different identifier — existing records are never overwritten.")
        except db.FluidIQError as exc:
            ui.show_error(exc)
    if last := st.session_state.get("last_registered"):
        c1, c2, _ = st.columns([1, 1, 3])
        if c1.button(f"Add measurements to {last}"):
            st.session_state["entry_sample"] = last
            st.switch_page("views/measurements.py")
        if c2.button(f"Open profile of {last}"):
            ui.go_to_profile(last)

# ---------------------------------------------------------------- register list
with tab_list:
    with st.container(border=True):
        c1, c2, c3, c4 = st.columns([1.6, 1.4, 1.4, 1])
        search = c1.text_input("Search", placeholder="ID, name, source, location, analyst…", key="s_search")
        cats = c2.multiselect("Fluid category", FLUID_CATEGORIES, key="s_cats", placeholder="All")
        d_min, d_max = ui.data_bounds(conn)
        with c3:
            d_from, d_to = ui.date_range_filter("s_dates", d_min, d_max, "Collection date")
        with c4:
            origin = ui.origin_filter("s_origin")
        status = st.radio("Status", ["All", "Awaiting analysis", "Has open flags", "Incomplete record"],
                          horizontal=True, key="s_status")
    df = db.list_samples(conn, search=search, categories=cats, date_from=d_from, date_to=d_to,
                         data_origin=origin)
    if status == "Awaiting analysis":
        df = df[df["n_measurements"] == 0]
    elif status == "Has open flags":
        df = df[df["open_flags"] > 0]
    elif status == "Incomplete record":
        inc = db.incomplete_samples(conn)
        df = df[df["sample_id"].isin(inc["sample_id"])]
    st.caption(f"{len(df)} sample(s) match. Select a row to open its profile.")
    view = df[["sample_id", "sample_name", "fluid_category", "sample_source", "collection_location",
               "collection_date", "analysis_date", "analyst_id", "n_measurements", "open_flags",
               "is_demo"]].rename(columns={
        "sample_id": "Sample ID", "sample_name": "Name", "fluid_category": "Category",
        "sample_source": "Source", "collection_location": "Location", "collection_date": "Collected",
        "analysis_date": "Analysed", "analyst_id": "Analyst", "n_measurements": "Results",
        "open_flags": "Open flags", "is_demo": "Demo"})
    view["Demo"] = view["Demo"].astype(bool)
    event = st.dataframe(view, hide_index=True, width="stretch", height=430,
                         on_select="rerun", selection_mode="single-row", key="sample_table")
    rows = event.selection.rows if event and event.selection else []
    if rows:
        chosen = view.iloc[rows[0]]["Sample ID"]
        c1, c2, _ = st.columns([1, 1, 3])
        if c1.button(f"Open profile: {chosen}", type="primary"):
            ui.go_to_profile(chosen)
        if c2.button(f"Add measurements to {chosen}"):
            st.session_state["entry_sample"] = chosen
            st.switch_page("views/measurements.py")

# ---------------------------------------------------------------- edit
with tab_edit:
    all_s = db.list_samples(conn)
    if all_s.empty:
        ui.empty_state("No samples registered yet.")
    else:
        options = all_s["sample_id"].tolist()
        labels = dict(zip(all_s["sample_id"], all_s.apply(ui.sample_label, axis=1)))
        sid = st.selectbox("Sample to edit", options, format_func=labels.get, key="edit_sid")
        s = db.get_sample(conn, sid)
        ui.note("Sample IDs cannot be changed. Every edited field is recorded in the audit trail with "
                "its original value, revised value, reason and timestamp.")
        with st.form(f"edit_{sid}"):
            c1, c2 = st.columns(2)
            name = c1.text_input("Sample name *", s["sample_name"])
            cat = c2.selectbox("Fluid category", FLUID_CATEGORIES,
                               index=FLUID_CATEGORIES.index(s["fluid_category"]))
            c1, c2, c3 = st.columns(3)
            source = c1.text_input("Sample source", s["sample_source"] or "")
            location = c2.text_input("Collection location", s["collection_location"] or "")
            analyst = c3.text_input("Analyst identifier", s["analyst_id"] or "")
            c1, c2, c3 = st.columns(3)
            cdate = c1.date_input("Collection date", value=date.fromisoformat(s["collection_date"])
                                  if s["collection_date"] else None, format="YYYY-MM-DD")
            ctime = c2.time_input("Collection time", value=pd.to_datetime(s["collection_time"]).time()
                                  if s["collection_time"] else None, step=300)
            adate = c3.date_input("Analysis date", value=date.fromisoformat(s["analysis_date"])
                                  if s["analysis_date"] else None, format="YYYY-MM-DD")
            description = st.text_area("Sample description", s["description"] or "", height=70)
            comments = st.text_area("Comments", s["comments"] or "", height=70)
            c1, c2 = st.columns([2, 1])
            reason = c1.text_input("Reason for change *", placeholder="e.g. Location transcribed incorrectly")
            editor = c2.text_input("Edited by", placeholder="Analyst ID")
            save = st.form_submit_button("Save changes", type="primary")
        if save:
            try:
                changed = db.update_sample(conn, sid, {
                    "sample_name": name, "fluid_category": cat, "sample_source": source,
                    "collection_location": location, "analyst_id": analyst, "collection_date": cdate,
                    "collection_time": ctime, "analysis_date": adate, "description": description,
                    "comments": comments}, reason=reason, performed_by=editor or None)
                if changed:
                    if "fluid_category" in changed:
                        from fluidiq.validation import run_validation
                        run_validation(conn)
                    st.success(f"Updated {', '.join(changed)}.")
                else:
                    st.info("No changes detected.")
            except db.FluidIQError as exc:
                ui.show_error(exc)
        hist = db.list_audit(conn, "sample", [sid])
        if not hist.empty:
            ui.section("Change history for this sample")
            st.dataframe(hist[["timestamp", "action", "field_name", "original_value", "revised_value",
                               "reason", "performed_by"]], hide_index=True, width="stretch")
