"""Module A — Executive dashboard. Every figure is computed from database records."""
from __future__ import annotations

import pandas as pd
import plotly.express as px
import streamlit as st

from fluidiq import analysis, database as db, ui
from fluidiq.config import CATEGORY_COLOURS, FLAG_TYPES, FLUID_CATEGORIES, PARAMETER_NAMES, PARAMETERS

conn = ui.get_conn()
ui.page_header("Operations Overview",
               "Sample throughput, data quality and fluid properties across registered samples.")
ui.synthetic_banner(conn)

counts = db.table_counts(conn)
if counts["samples"] == 0:
    ui.empty_state("The database is empty. Register a sample, import a CSV file, or load the clearly "
                   "labelled synthetic demonstration dataset to explore FluidIQ.")
    c1, c2, _ = st.columns([1, 1, 2])
    if c1.button("Go to Data Management", type="primary"):
        st.switch_page("views/data_management.py")
    if c2.button("Register a sample"):
        st.switch_page("views/samples.py")
    st.stop()

# ---------------------------------------------------------------- filters
d_min, d_max = ui.data_bounds(conn)
with st.container(border=True):
    f1, f2, f3, f4, f5 = st.columns([1.6, 1.3, 1.4, 1.1, 1.1])
    with f1:
        d_from, d_to = ui.date_range_filter("ov_dates", d_min, d_max)
    with f2:
        cats = ui.category_filter("ov_cats")
    all_samples = db.list_samples(conn, categories=cats)
    with f3:
        sample_ids = st.multiselect("Sample ID", all_samples["sample_id"].tolist(), key="ov_samples",
                                    placeholder="All samples")
    with f4:
        param = st.selectbox("Parameter", PARAMETER_NAMES, key="ov_param",
                             help="Used by the distribution and sample comparison charts.")
    with f5:
        origin = ui.origin_filter("ov_origin")

samples = db.list_samples(conn, categories=cats, date_from=d_from, date_to=d_to, data_origin=origin)
if sample_ids:
    samples = samples[samples["sample_id"].isin(sample_ids)]
meas = db.list_measurements(conn, sample_ids=sample_ids or None, categories=cats, date_from=d_from,
                            date_to=d_to, exclude_scope="Dashboard statistics", data_origin=origin)
# A sample is in scope if registered in range OR measured in range.
in_scope_ids = set(samples["sample_id"]) | set(meas["sample_id"])
samples_scope = db.list_samples(conn, categories=cats, data_origin=origin)
samples_scope = samples_scope[samples_scope["sample_id"].isin(in_scope_ids)]

k = analysis.dashboard_kpis(conn, samples_scope, meas)

cols = st.columns(6)
with cols[0]:
    ui.kpi("Samples registered", k["total_samples"], "in current filter")
with cols[1]:
    ui.kpi("Measurements", k["total_measurements"], f"{meas['parameter'].nunique()} parameters")
with cols[2]:
    ui.kpi("Awaiting analysis", k["awaiting_analysis"], "samples with no results",
           attention=k["awaiting_analysis"] > 0)
with cols[3]:
    ui.kpi("Requiring review", k["requiring_review"], "measurements with open flags",
           attention=k["requiring_review"] > 0)
with cols[4]:
    ui.kpi("Missing / incomplete", k["missing_or_incomplete"],
           f"{k['missing_values']} values · {k['incomplete_samples']} samples",
           attention=k["missing_or_incomplete"] > 0)
with cols[5]:
    ui.kpi("Fluid categories", k["categories"], f"of {len(FLUID_CATEGORIES)} supported")

st.write("")
cmap = CATEGORY_COLOURS

# ---------------------------------------------------------------- row 1
c1, c2 = st.columns([1.6, 1])
with c1:
    if meas.empty or meas["measured_date"].isna().all():
        ui.empty_state("No dated measurements in the current filter.")
    else:
        t = meas.dropna(subset=["measured_date"]).copy()
        t["week"] = t["measured_date"].dt.to_period("W-MON").dt.start_time
        g = t.groupby(["week", "fluid_category"]).size().reset_index(name="Measurements")
        fig = px.bar(g, x="week", y="Measurements", color="fluid_category", color_discrete_map=cmap,
                     category_orders={"fluid_category": FLUID_CATEGORIES},
                     title="Measurements recorded per week",
                     labels={"week": "", "fluid_category": "Category"})
        fig.update_traces(hovertemplate="%{x|%d %b %Y}<br>%{y} measurements<extra>%{fullData.name}</extra>")
        ui.chart(fig)
with c2:
    if samples_scope.empty:
        ui.empty_state("No samples in the current filter.")
    else:
        g = samples_scope["fluid_category"].value_counts().reindex(FLUID_CATEGORIES).dropna().reset_index()
        g.columns = ["Category", "Samples"]
        fig = px.bar(g, y="Category", x="Samples", orientation="h", color="Category",
                     color_discrete_map=cmap, title="Samples by fluid category", text="Samples",
                     category_orders={"Category": FLUID_CATEGORIES})
        fig.update_layout(showlegend=False, yaxis=dict(title=None))
        fig.update_traces(textposition="outside", cliponaxis=False,
                          hovertemplate="%{y}: %{x} samples<extra></extra>")
        ui.chart(fig)

# ---------------------------------------------------------------- row 2
unit = PARAMETERS[param].canonical_unit
pm = meas[(meas["parameter"] == param) & meas["canonical_value"].notna()]
c1, c2 = st.columns(2)
with c1:
    if pm.empty:
        ui.empty_state(f"No usable {param} values in the current filter.")
    else:
        fig = px.box(pm, x="fluid_category", y="canonical_value", color="fluid_category",
                     color_discrete_map=cmap, points="all",
                     category_orders={"fluid_category": FLUID_CATEGORIES},
                     hover_data={"sample_id": True, "canonical_value": ":.2f", "fluid_category": False},
                     title=f"{param} distribution by category (n = {len(pm)})",
                     labels={"canonical_value": f"{param} ({unit})", "fluid_category": ""})
        fig.update_layout(showlegend=False)
        ui.chart(fig)
with c2:
    if pm.empty:
        ui.empty_state(f"No usable {param} values to compare between samples.")
    else:
        latest = pm.sort_values("measured_date").groupby("sample_id").tail(1)
        latest = latest.sort_values("canonical_value", ascending=False).head(25)
        fig = px.bar(latest, x="sample_id", y="canonical_value", color="fluid_category",
                     color_discrete_map=cmap, category_orders={"fluid_category": FLUID_CATEGORIES},
                     title=f"Sample comparison — latest {param}"
                           + (" (top 25)" if pm["sample_id"].nunique() > 25 else ""),
                     labels={"canonical_value": f"{param} ({unit})", "sample_id": "",
                             "fluid_category": "Category"},
                     hover_data={"sample_name": True, "measured_at": True})
        fig.update_xaxes(tickangle=-45)
        ui.chart(fig)

# ---------------------------------------------------------------- row 3
c1, c2 = st.columns([1, 1])
with c1:
    flags = db.list_flags(conn, status="Open")
    flags = flags[flags["measurement_id"].isin(meas["measurement_id"])] if not flags.empty else flags
    if flags.empty:
        ui.empty_state("No open validation flags in the current filter.")
    else:
        flags["Flag"] = flags["flag_type"].map(FLAG_TYPES)
        g = flags.groupby(["Flag", "severity"]).size().reset_index(name="Flags")
        order = g.groupby("Flag")["Flags"].sum().sort_values(ascending=True).index.tolist()
        fig = px.bar(g, y="Flag", x="Flags", color="severity", orientation="h",
                     color_discrete_map=ui.STATUS_COLOURS,
                     category_orders={"severity": ["High", "Medium", "Low"], "Flag": order[::-1]},
                     title=f"Open validation flags ({len(flags)} on {flags['measurement_id'].nunique()} "
                           "measurements)", labels={"severity": "Severity", "Flag": ""})
        ui.chart(fig)
        if st.button("Review flagged measurements"):
            st.switch_page("views/validation.py")
with c2:
    ui.section("Recent activity")
    recent = db.list_samples(conn, data_origin=origin).sort_values("created_at", ascending=False).head(6)
    if not recent.empty:
        st.dataframe(
            recent[["sample_id", "sample_name", "fluid_category", "collection_date", "n_measurements",
                    "open_flags"]].rename(columns={
                        "sample_id": "Sample ID", "sample_name": "Name", "fluid_category": "Category",
                        "collection_date": "Collected", "n_measurements": "Results",
                        "open_flags": "Open flags"}),
            hide_index=True, width="stretch", height=250)
    audit = db.list_audit(conn, limit=8)
    if not audit.empty:
        st.caption("Latest recorded actions")
        st.dataframe(audit[["timestamp", "entity_type", "entity_id", "action", "reason"]].rename(
            columns={"timestamp": "Time", "entity_type": "Record type", "entity_id": "Record",
                     "action": "Action", "reason": "Reason"}),
            hide_index=True, width="stretch", height=250)

ui.disclaimer()
