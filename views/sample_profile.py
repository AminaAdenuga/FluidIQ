"""Module G — Individual sample profile."""
from __future__ import annotations

import html

import pandas as pd
import plotly.express as px
import streamlit as st

from fluidiq import analysis, database as db, reports, ui
from fluidiq.config import APPLICABLE_PARAMETERS, FLAG_TYPES, PARAMETERS, SYNTHETIC_LABEL
from fluidiq.limits import ABOVE, BELOW, NO_LIMIT, REVIEW, WITHIN

conn = ui.get_conn()
ui.page_header("Sample Profile", "Complete record of a single sample: details, results, limits, "
                                 "validation and history.")

all_s = db.list_samples(conn)
if all_s.empty:
    ui.empty_state("No samples registered yet.")
    st.stop()

ids = all_s["sample_id"].tolist()
labels = dict(zip(all_s["sample_id"], all_s.apply(ui.sample_label, axis=1)))
pre = st.session_state.get("profile_sample")
with_results = all_s.index[all_s["n_measurements"] > 0]
default_idx = ids.index(pre) if pre in ids else (int(with_results[0]) if len(with_results) else 0)
sid = st.selectbox("Sample", ids, index=default_idx, format_func=labels.get)
st.session_state["profile_sample"] = sid
s = db.get_sample(conn, sid)
meas = analysis.sample_measurements_with_status(conn, sid)
open_flags = db.list_flags(conn, status="Open", sample_ids=[sid])

if s["is_demo"]:
    st.markdown(f'<div class="fiq-banner">{html.escape(SYNTHETIC_LABEL)}</div>', unsafe_allow_html=True)

# ---------------------------------------------------------------- headline
c = st.columns(5)
with c[0]:
    ui.kpi("Fluid category", s["fluid_category"])
with c[1]:
    ui.kpi("Measurements", len(meas), f"{meas['parameter'].nunique() if not meas.empty else 0} parameters")
with c[2]:
    n_out = int(meas["limit_status"].isin([ABOVE, BELOW]).sum()) if not meas.empty else 0
    ui.kpi("Outside configured range", n_out, "above or below", attention=n_out > 0)
with c[3]:
    ui.kpi("Open flags", len(open_flags), f"on {open_flags['measurement_id'].nunique() if not open_flags.empty else 0} "
                                          "measurements", attention=len(open_flags) > 0)
with c[4]:
    ui.kpi("Analysis status", "Awaiting" if meas.empty else "Results recorded",
           f"analysed {s['analysis_date'] or '—'}")

st.write("")
left, right = st.columns([1, 1.25])
with left:
    ui.section("Sample information")
    info = {
        "Sample ID": s["sample_id"], "Sample name": s["sample_name"], "Fluid category": s["fluid_category"],
        "Sample source": s["sample_source"], "Collection location": s["collection_location"],
        "Collection date": s["collection_date"], "Collection time": s["collection_time"],
        "Analysis date": s["analysis_date"], "Analyst": s["analyst_id"], "Description": s["description"],
        "Comments": s["comments"], "Registered": s["created_at"], "Last updated": s["updated_at"],
    }
    st.dataframe(pd.DataFrame({"Field": info.keys(), "Value": [v if v else "—" for v in info.values()]}),
                 hide_index=True, width="stretch", height=495)
with right:
    ui.section("Automated observations")
    st.caption("Generated automatically from the recorded values below. These are factual summaries, "
               "not an analyst's interpretation, and do not establish compliance or safety.")
    obs = analysis.sample_observations(conn, sid)
    st.markdown('<ul class="fiq-obs">' + "".join(f"<li>{html.escape(o)}</li>" for o in obs) + "</ul>",
                unsafe_allow_html=True)
    expected = APPLICABLE_PARAMETERS[s["fluid_category"]]
    measured = set(meas["parameter"]) if not meas.empty else set()
    not_measured = [p for p in expected if p not in measured]
    if not_measured:
        st.caption(f"Typical {s['fluid_category']} parameters not yet recorded: {', '.join(not_measured)}.")
    b1, b2, b3 = st.columns(3)
    if b1.button("Add measurements", width="stretch"):
        st.session_state["entry_sample"] = sid
        st.switch_page("views/measurements.py")
    try:
        b2.download_button("PDF report", reports.build_sample_report_pdf(conn, [sid]),
                           file_name=f"FluidIQ_{sid}_report.pdf", mime="application/pdf", width="stretch")
    except Exception as exc:  # report errors should not break the profile page
        b2.error(f"PDF unavailable: {exc}")
    b3.download_button("CSV results", reports.sample_results_csv(conn, [sid]),
                       file_name=f"FluidIQ_{sid}_results.csv", mime="text/csv", width="stretch")

# ---------------------------------------------------------------- measured values
ui.section("Measured values")
if meas.empty:
    ui.empty_state("No measurements recorded for this sample yet.")
else:
    flag_map = open_flags.groupby("measurement_id")["flag_type"].apply(
        lambda s_: ", ".join(FLAG_TYPES[f] for f in s_)).to_dict() if not open_flags.empty else {}
    t = pd.DataFrame({
        "ID": meas["measurement_id"],
        "Parameter": meas["parameter"],
        "Entered": meas["raw_value"].fillna("(blank)"),
        "Value": meas["value"],
        "Unit": meas["unit"],
        "Measured": meas["measured_at"],
        "Configured range": meas["limit_range"] + meas["limit_synthetic"].map({True: " (synthetic)", False: ""}),
        "Range status": meas["limit_status"],
        "Open flags": meas["measurement_id"].map(flag_map).fillna(""),
        "Review": meas["review_status"],
        "Excluded from": meas["excluded_scope"].fillna(""),
        "Method": meas["method"],
        "Comments": meas["comments"],
    })
    st.dataframe(t, hide_index=True, width="stretch",
                 column_config={"Value": st.column_config.NumberColumn(format="%.4g")})
    st.caption("'Entered' shows the value exactly as originally recorded or uploaded; 'Value' is the "
               "current working value (changed only by an audited correction).")

    # Position of each value within its configured range (only where a limit exists)
    lim = meas[meas["limit_status"].isin([WITHIN, ABOVE, BELOW]) & meas["value"].notna()]
    if not lim.empty:
        ui.section("Results relative to configured ranges")
        counts = meas["limit_status"].value_counts().reindex([WITHIN, BELOW, ABOVE, REVIEW, NO_LIMIT]).fillna(0)
        c = st.columns(5)
        for col, (k, v) in zip(c, counts.items()):
            col.metric(k, int(v))
        trend = meas[meas["value"].notna()]
        if trend["measured_date"].nunique() > 1:
            fig = px.line(trend.sort_values("measured_date"), x="measured_date", y="canonical_value",
                          facet_col="parameter", facet_col_wrap=3, markers=True,
                          labels={"canonical_value": "Value (standard unit)", "measured_date": ""})
            fig.update_yaxes(matches=None)
            ui.chart(fig, 420)

# ---------------------------------------------------------------- limits, flags
c1, c2 = st.columns(2)
with c1:
    ui.section(f"Reference limits configured for {s['fluid_category']}")
    lims = db.list_reference_limits(conn, active_only=True)
    lims = lims[lims["fluid_category"] == s["fluid_category"]]
    if lims.empty:
        ui.empty_state("No reference limits configured for this category.")
    else:
        st.dataframe(lims[["parameter", "lower_limit", "upper_limit", "unit", "effective_date",
                           "is_synthetic", "reference_source"]].rename(columns={
            "parameter": "Parameter", "lower_limit": "Lower", "upper_limit": "Upper", "unit": "Unit",
            "effective_date": "Effective", "is_synthetic": "Synthetic", "reference_source": "Source"})
            .assign(Synthetic=lambda d: d["Synthetic"].astype(bool)), hide_index=True, width="stretch")
with c2:
    ui.section("Validation results")
    all_flags = db.list_flags(conn, status=None, sample_ids=[sid], include_superseded=True)
    if all_flags.empty:
        ui.empty_state("No validation flags have been raised for this sample.")
    else:
        st.dataframe(pd.DataFrame({
            "Measurement": all_flags["measurement_id"].astype(str) + " " + all_flags["parameter"],
            "Flag": all_flags["flag_type"].map(FLAG_TYPES),
            "Severity": all_flags["severity"], "Status": all_flags["status"],
            "Reason": all_flags["reason"], "Resolution": all_flags["resolution"].fillna(""),
        }), hide_index=True, width="stretch")
        if not open_flags.empty and st.button("Review these flags"):
            st.session_state["val_sample"] = sid
            st.switch_page("views/validation.py")

# ---------------------------------------------------------------- comments and history
ui.section("Analyst comments and review notes")
notes = []
if s["comments"]:
    notes.append(("Sample", s["comments"]))
for r in meas.itertuples(index=False) if not meas.empty else []:
    if pd.notna(r.comments) and r.comments:
        notes.append((f"{r.parameter} #{r.measurement_id}", r.comments))
    if pd.notna(r.review_note) and r.review_note:
        notes.append((f"{r.parameter} #{r.measurement_id} (review: {r.review_status})", r.review_note))
if notes:
    st.dataframe(pd.DataFrame(notes, columns=["Record", "Comment"]), hide_index=True, width="stretch")
else:
    st.caption("No comments recorded.")

ui.section("Correction history")
hist = reports.correction_history(conn, sid)
if hist.empty:
    st.caption("No edits, corrections or review decisions recorded for this sample.")
else:
    st.dataframe(hist[["timestamp", "record", "action", "field_name", "original_value", "revised_value",
                       "reason", "performed_by"]].rename(columns={
        "timestamp": "Timestamp", "record": "Record", "action": "Action", "field_name": "Field",
        "original_value": "Original value", "revised_value": "Revised value", "reason": "Reason",
        "performed_by": "By"}), hide_index=True, width="stretch")

ui.disclaimer()
