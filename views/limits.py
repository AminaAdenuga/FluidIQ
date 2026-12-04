"""Module E — Reference limit management."""
from __future__ import annotations

from datetime import date

import pandas as pd
import plotly.express as px
import streamlit as st

from fluidiq import database as db, ui
from fluidiq.config import FLUID_CATEGORIES, PARAMETER_NAMES, PARAMETERS
from fluidiq.limits import ABOVE, BELOW, NO_LIMIT, REVIEW, WITHIN, evaluate_frame
from fluidiq.validation import run_validation

STATUS_ORDER = [WITHIN, BELOW, ABOVE, REVIEW, NO_LIMIT]

conn = ui.get_conn()
ui.page_header("Reference Limits",
               "Configure the lower and upper reference ranges each fluid category is compared against.")
ui.synthetic_banner(conn)
ui.note("FluidIQ does not ship any official or regulatory limits. Every limit here was entered by a user "
        "(or is a clearly marked synthetic demonstration limit). Comparing a value with a configured range "
        "does not establish compliance, safety or suitability for discharge — the applicable requirement "
        "and its interpretation remain the responsibility of qualified personnel.")

tab_list, tab_add, tab_edit, tab_status = st.tabs(
    ["Configured limits", "Add limit", "Edit / deactivate", "Status overview"])

limits = db.list_reference_limits(conn)

# ---------------------------------------------------------------- list
with tab_list:
    show_inactive = st.toggle("Show inactive limits", value=False)
    view = limits if show_inactive else limits[limits["active"] == 1]
    if view.empty:
        ui.empty_state("No reference limits configured. Use 'Add limit' to define one.")
    else:
        st.dataframe(pd.DataFrame({
            "ID": view["limit_id"], "Category": view["fluid_category"], "Parameter": view["parameter"],
            "Lower": view["lower_limit"], "Upper": view["upper_limit"], "Unit": view["unit"],
            "Effective from": view["effective_date"],
            "Type": view["is_synthetic"].map({1: "SYNTHETIC DEMO", 0: "User-defined"}),
            "Reference source": view["reference_source"], "Specification": view["specification"],
            "Active": view["active"].astype(bool),
        }), hide_index=True, width="stretch", height=420,
            column_config={"Lower": st.column_config.NumberColumn(format="%.4g"),
                           "Upper": st.column_config.NumberColumn(format="%.4g")})
        ui.section("Coverage: which category/parameter pairs have an active limit")
        act = limits[limits["active"] == 1]
        cov = pd.DataFrame("—", index=FLUID_CATEGORIES, columns=PARAMETER_NAMES)
        for r in act.itertuples(index=False):
            lo = "" if pd.isna(r.lower_limit) else f"{r.lower_limit:g}"
            hi = "" if pd.isna(r.upper_limit) else f"{r.upper_limit:g}"
            cov.loc[r.fluid_category, r.parameter] = f"{lo}–{hi}" if lo and hi else (f"≥{lo}" if lo else f"≤{hi}")
        st.dataframe(cov, width="stretch")
        st.caption("Values shown in each limit's own unit. If several limits exist, the latest effective one "
                   "is shown here; comparisons use the limit effective on the measurement date.")

# ---------------------------------------------------------------- add
with tab_add:
    c1, c2 = st.columns(2)
    cat = c1.selectbox("Fluid category *", FLUID_CATEGORIES, key="l_cat")
    param = c2.selectbox("Parameter *", PARAMETER_NAMES, key="l_param")
    with st.form("add_limit"):
        c1, c2, c3 = st.columns(3)
        lower = c1.text_input("Lower limit", placeholder="leave blank if none")
        upper = c2.text_input("Upper limit", placeholder="leave blank if none")
        unit = c3.selectbox("Unit *", PARAMETERS[param].units)
        c1, c2 = st.columns(2)
        source = c1.text_input("Reference source *", placeholder="e.g. Client specification, internal SOP")
        spec = c2.text_input("Applicable specification", placeholder="e.g. Spec. ID and revision")
        c1, c2 = st.columns(2)
        eff = c1.date_input("Effective date *", value=date.today(), format="YYYY-MM-DD")
        synthetic = c2.checkbox("Mark as synthetic / illustrative limit", value=False,
                                help="Tick if this limit is not taken from a real specification.")
        notes_ = st.text_input("Notes")
        who = st.text_input("Entered by")
        add = st.form_submit_button("Add reference limit", type="primary")
    if add:
        try:
            lid = db.add_reference_limit(conn, {
                "fluid_category": cat, "parameter": param, "lower_limit": lower or None,
                "upper_limit": upper or None, "unit": unit, "reference_source": source,
                "specification": spec, "effective_date": eff, "is_synthetic": synthetic, "notes": notes_,
            }, performed_by=who or None)
            res = run_validation(conn)
            st.success(f"Limit #{lid} added for {param} ({cat}). Validation re-run: {res['open']} open flags.")
        except db.FluidIQError as exc:
            ui.show_error(exc)

# ---------------------------------------------------------------- edit
with tab_edit:
    if limits.empty:
        ui.empty_state("No limits to edit.")
    else:
        lbl = {r.limit_id: f"#{r.limit_id} {r.fluid_category} — {r.parameter} "
                           f"({'active' if r.active else 'inactive'}, from {r.effective_date})"
               for r in limits.itertuples(index=False)}
        lid = st.selectbox("Limit", list(lbl), format_func=lbl.get)
        cur = limits[limits["limit_id"] == lid].iloc[0]
        units = PARAMETERS[cur["parameter"]].units
        with st.form(f"edit_limit_{lid}"):
            c1, c2, c3 = st.columns(3)
            lower = c1.text_input("Lower limit", "" if pd.isna(cur["lower_limit"]) else f"{cur['lower_limit']:.15g}")
            upper = c2.text_input("Upper limit", "" if pd.isna(cur["upper_limit"]) else f"{cur['upper_limit']:.15g}")
            unit = c3.selectbox("Unit", units, index=units.index(cur["unit"]) if cur["unit"] in units else 0)
            c1, c2 = st.columns(2)
            source = c1.text_input("Reference source", cur["reference_source"])
            spec = c2.text_input("Applicable specification", cur["specification"] or "")
            c1, c2, c3 = st.columns(3)
            eff = c1.date_input("Effective date", value=date.fromisoformat(cur["effective_date"]), format="YYYY-MM-DD")
            synthetic = c2.checkbox("Synthetic / illustrative", value=bool(cur["is_synthetic"]))
            active = c3.checkbox("Active", value=bool(cur["active"]),
                                 help="Inactive limits are kept for history but not used for comparisons.")
            reason = st.text_input("Reason for change *")
            who = st.text_input("Changed by")
            save = st.form_submit_button("Save changes", type="primary")
        if save:
            try:
                changed = db.update_reference_limit(conn, lid, {
                    "lower_limit": lower or None, "upper_limit": upper or None, "unit": unit,
                    "reference_source": source, "specification": spec, "effective_date": eff,
                    "is_synthetic": synthetic, "active": active}, reason, who or None)
                if changed:
                    res = run_validation(conn)
                    st.success(f"Updated {', '.join(changed)}. Validation re-run: {res['open']} open flags.")
                else:
                    st.info("No changes detected.")
            except db.FluidIQError as exc:
                ui.show_error(exc)
        h = db.list_audit(conn, "reference_limit", [str(lid)])
        if not h.empty:
            ui.section("Change history")
            st.dataframe(h[["timestamp", "action", "field_name", "original_value", "revised_value", "reason",
                            "performed_by"]], hide_index=True, width="stretch")

# ---------------------------------------------------------------- status overview
with tab_status:
    c1, c2 = st.columns(2)
    cats = c1.multiselect("Fluid category", FLUID_CATEGORIES, placeholder="All", key="ls_cat")
    params = c2.multiselect("Parameter", PARAMETER_NAMES, placeholder="All", key="ls_param")
    m = db.list_measurements(conn, categories=cats, parameters=params)
    if m.empty:
        ui.empty_state("No measurements to compare.")
    else:
        ev = evaluate_frame(m, db.list_reference_limits(conn, active_only=True))
        counts = ev["limit_status"].value_counts().reindex(STATUS_ORDER).fillna(0).astype(int)
        cols = st.columns(5)
        for col, (k_, v) in zip(cols, counts.items()):
            with col:
                ui.kpi(k_, v, attention=k_ in (ABOVE, BELOW, REVIEW) and v > 0)
        g = ev.groupby(["parameter", "limit_status"]).size().reset_index(name="Measurements")
        fig = px.bar(g, x="Measurements", y="parameter", color="limit_status", orientation="h",
                     category_orders={"limit_status": STATUS_ORDER},
                     color_discrete_map={WITHIN: "#0aac23", BELOW: "#257de0", ABOVE: "#dc3c3d",
                                         REVIEW: "#fbb315", NO_LIMIT: "#B8C2CE"},
                     title="Range status by parameter", labels={"parameter": "", "limit_status": "Status"})
        ui.chart(fig, 380)
        st.caption("Status describes the position of a value relative to a configured range only. "
                   "Green = within the configured range; it is not a statement of compliance or safety.")
        st.dataframe(pd.DataFrame({
            "Measurement": ev["measurement_id"], "Sample": ev["sample_id"], "Category": ev["fluid_category"],
            "Parameter": ev["parameter"], "Value": ev["value"], "Unit": ev["unit"],
            "Configured range": ev["limit_range"], "Synthetic limit": ev["limit_synthetic"],
            "Status": ev["limit_status"], "Explanation": ev["limit_explanation"],
        }), hide_index=True, width="stretch", height=380,
            column_config={"Value": st.column_config.NumberColumn(format="%.4g")})
