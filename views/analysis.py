"""Module F — Fluid analysis workspace."""
from __future__ import annotations

import pandas as pd
import plotly.express as px
import streamlit as st

from fluidiq import analysis, database as db, reports, ui
from fluidiq.config import CATEGORY_COLOURS, CORRELATION_MIN_PAIRS, FLUID_CATEGORIES, PARAMETER_NAMES, PARAMETERS

conn = ui.get_conn()
ui.page_header("Fluid Analysis",
               "Compare samples, examine trends, distributions and relationships between fluid properties.")
ui.synthetic_banner(conn)

if db.table_counts(conn)["measurements"] == 0:
    ui.empty_state("No measurements recorded yet. Enter or import measurements to use the analysis workspace.")
    st.stop()

d_min, d_max = ui.data_bounds(conn)
with st.container(border=True):
    c1, c2, c3 = st.columns([1.2, 1.2, 1])
    cats = c1.multiselect("Fluid category", FLUID_CATEGORIES, key="a_cats", placeholder="All categories")
    avail = db.list_samples(conn, categories=cats)
    avail = avail[avail["n_measurements"] > 0]
    sample_ids = c2.multiselect("Samples", avail["sample_id"].tolist(), key="a_samples",
                                placeholder="All samples in selected categories")
    with c3:
        d_from, d_to = ui.date_range_filter("a_dates", d_min, d_max, "Measurement date")
    c1, c2 = st.columns([2.4, 1])
    params = c1.multiselect("Parameters", PARAMETER_NAMES, default=["pH", "Conductivity", "Chloride"],
                            key="a_params")
    with c2:
        origin = ui.origin_filter("a_origin")

if not params:
    st.info("Select at least one parameter.")
    st.stop()

all_m = db.list_measurements(conn, sample_ids=sample_ids or None, parameters=params, categories=cats,
                             date_from=d_from, date_to=d_to, data_origin=origin)
m = db.list_measurements(conn, sample_ids=sample_ids or None, parameters=params, categories=cats,
                         date_from=d_from, date_to=d_to, exclude_scope="Fluid Analysis workspace",
                         data_origin=origin)
n_excluded = len(all_m) - len(m)
usable = m[m["canonical_value"].notna()]
n_unusable = len(m) - len(usable)

st.markdown(
    f"**{len(m)}** measurement records from **{m['sample_id'].nunique()}** samples in scope · "
    f"**{len(usable)}** usable numeric values · **{n_unusable}** missing, non-numeric or in an unconvertible unit"
    f" · **{n_excluded}** excluded from this workspace after review.")
st.caption("All values are shown in each parameter's standard unit. Records entered in alternative units are "
           "converted for display only; stored values are unchanged. Records with unrecognised units cannot "
           "be converted and are omitted from charts.")

if usable.empty:
    ui.empty_state("No usable values for the current selection.")
    st.stop()

cmap = CATEGORY_COLOURS
tabs = st.tabs(["Trends", "Sample comparison", "Distributions", "Relationships", "Summary statistics"])


def unit_of(p: str) -> str:
    return PARAMETERS[p].canonical_unit


# ---------------------------------------------------------------- trends
with tabs[0]:
    group_by = st.radio("Trend lines by", ["Collection location", "Fluid category", "Sample"],
                        horizontal=True, key="trend_group")
    samples_meta = db.list_samples(conn)[["sample_id", "collection_location"]]
    d = usable.merge(samples_meta, on="sample_id", how="left").dropna(subset=["measured_date"])
    d["collection_location"] = d["collection_location"].fillna("(location not recorded)")
    key = {"Collection location": "collection_location", "Fluid category": "fluid_category",
           "Sample": "sample_id"}[group_by]
    for p in params:
        dp = d[d["parameter"] == p].sort_values("measured_date")
        if dp.empty:
            st.caption(f"{p}: no usable dated values.")
            continue
        if dp["measured_date"].nunique() < 2:
            st.caption(f"{p}: values exist for only one date; a trend cannot be shown.")
            continue
        n_series = dp[key].nunique()
        kwargs = dict(color=key)
        if key == "fluid_category":
            kwargs["color_discrete_map"] = cmap
        if n_series > 8:
            st.caption(f"{p}: {n_series} series selected — showing points only; narrow the selection "
                       "for clearer trend lines.")
        fig = px.line(dp, x="measured_date", y="canonical_value", markers=True,
                      hover_data={"sample_id": True, "fluid_category": True, "canonical_value": ":.3g"},
                      title=f"{p} over time (n = {len(dp)})",
                      labels={"canonical_value": f"{p} ({unit_of(p)})", "measured_date": "",
                              key: group_by},
                      **kwargs)
        if n_series > 8:
            fig.update_traces(mode="markers")
        ui.chart(fig, 340)

# ---------------------------------------------------------------- comparison
with tabs[1]:
    st.caption("Mean of usable values per sample. Error bars show the range when a sample has more than one value.")
    for p in params:
        dp = usable[usable["parameter"] == p]
        if dp.empty:
            continue
        g = dp.groupby(["sample_id", "fluid_category"])["canonical_value"].agg(["mean", "min", "max", "count"]).reset_index()
        g = g.sort_values(["fluid_category", "sample_id"])
        fig = px.bar(g, x="sample_id", y="mean", color="fluid_category", color_discrete_map=cmap,
                     category_orders={"fluid_category": FLUID_CATEGORIES},
                     error_y=g["max"] - g["mean"], error_y_minus=g["mean"] - g["min"],
                     hover_data={"count": True, "min": ":.3g", "max": ":.3g"},
                     title=f"{p} by sample ({len(g)} samples)",
                     labels={"mean": f"{p} ({unit_of(p)})", "sample_id": "", "fluid_category": "Category",
                             "count": "n values"})
        fig.update_xaxes(tickangle=-45)
        ui.chart(fig, 360)

# ---------------------------------------------------------------- distributions
with tabs[2]:
    nb = st.slider("Histogram bins", 5, 60, 20, key="bins")
    cols = st.columns(2)
    for i, p in enumerate(params):
        dp = usable[usable["parameter"] == p]
        if dp.empty:
            continue
        with cols[i % 2]:
            fig = px.histogram(dp, x="canonical_value", color="fluid_category", color_discrete_map=cmap,
                               nbins=nb, barmode="overlay", opacity=0.75,
                               category_orders={"fluid_category": FLUID_CATEGORIES},
                               title=f"{p} distribution (n = {len(dp)})",
                               labels={"canonical_value": f"{p} ({unit_of(p)})", "fluid_category": "Category"})
            fig.update_yaxes(title="Count")
            ui.chart(fig, 330)
            if len(dp) < 10:
                st.caption(f"Only {len(dp)} values — the distribution shape is not reliable.")

# ---------------------------------------------------------------- relationships
with tabs[3]:
    if len(params) < 2:
        st.info("Select at least two parameters to explore relationships.")
    else:
        c1, c2 = st.columns(2)
        x = c1.selectbox("X parameter", params, index=0, key="rx")
        y = c2.selectbox("Y parameter", params, index=1, key="ry")
        if x == y:
            st.info("Choose two different parameters.")
        else:
            rel = analysis.relationship(usable, x, y)
            if rel.n_pairs:
                fig = px.scatter(rel.pairs, x=x, y=y, color="fluid_category", symbol="fluid_category",
                                 color_discrete_map=cmap, hover_data={"sample_id": True},
                                 category_orders={"fluid_category": FLUID_CATEGORIES},
                                 title=f"{y} vs {x} — {rel.n_pairs} samples with both values",
                                 labels={x: f"{x} ({unit_of(x)})", y: f"{y} ({unit_of(y)})",
                                         "fluid_category": "Category"})
                fig.update_traces(marker=dict(size=10))
                ui.chart(fig, 420)
            (st.info if rel.sufficient else st.warning)(rel.message)
            st.caption(f"Pairs are formed per sample (mean value of each parameter). FluidIQ reports a "
                       f"coefficient only when at least {CORRELATION_MIN_PAIRS} samples have both values. "
                       "Pooling different fluid categories can create or hide associations — filter by "
                       "category to check. No causal relationship is implied.")
            if rel.n_pairs and rel.pairs["fluid_category"].nunique() > 1:
                st.markdown("**By fluid category**")
                rows = []
                for cat, grp in rel.pairs.groupby("fluid_category"):
                    sub = analysis.relationship(usable[usable["fluid_category"] == cat], x, y)
                    rows.append({"Category": cat, "Paired samples": sub.n_pairs,
                                 "Pearson r": sub.pearson, "Spearman ρ": sub.spearman,
                                 "Reported": "Yes" if sub.sufficient else "Insufficient data"})
                st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch",
                             column_config={"Pearson r": st.column_config.NumberColumn(format="%.2f"),
                                            "Spearman ρ": st.column_config.NumberColumn(format="%.2f")})

# ---------------------------------------------------------------- summary
with tabs[4]:
    by = st.radio("Group statistics by", ["Parameter only", "Parameter and fluid category"], horizontal=True)
    if by == "Parameter only":
        stats = analysis.descriptive_stats(m)
    else:
        parts = []
        for cat, grp in m.groupby("fluid_category"):
            s = analysis.descriptive_stats(grp)
            s.insert(1, "Category", cat)
            parts.append(s)
        stats = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
    fmt = {c: st.column_config.NumberColumn(format="%.4g") for c in
           ["Mean", "Std dev", "Min", "Median", "Max"]}
    fmt["CV %"] = st.column_config.NumberColumn(format="%.1f")
    st.dataframe(stats, hide_index=True, width="stretch", column_config=fmt)
    st.caption("Std dev and CV are shown only where n ≥ 2. With small n, summary statistics are indicative only.")

    ui.section("Data completeness by sample and parameter")
    comp = m.assign(ok=m["canonical_value"].notna()).pivot_table(
        index="sample_id", columns="parameter", values="ok", aggfunc=lambda s: f"{int(s.sum())}/{len(s)}")
    comp = comp.reindex(columns=[p for p in params if p in comp.columns]).fillna("not measured")
    st.dataframe(comp, width="stretch", height=320)
    st.caption("Cells show usable values / records. 'not measured' means no record exists for that combination "
               "(not every parameter applies to every fluid category).")
    st.download_button("Download filtered data (CSV)", reports.measurements_export_csv(m.drop(columns=["measured_date"])),
                       "fluidiq_analysis_selection.csv", "text/csv")
