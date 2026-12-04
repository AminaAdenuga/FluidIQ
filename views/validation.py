"""Module D — Data validation engine: flags, review decisions and audit trail."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from fluidiq import database as db, ui
from fluidiq.config import (
    EXCLUSION_SCOPES,
    FLAG_TYPES,
    FLUID_CATEGORIES,
    OUTLIER_MIN_N,
    OUTLIER_Z_THRESHOLD,
    PARAMETERS,
)
from fluidiq.validation import REVIEW_ACTIONS, review_measurement, run_validation

conn = ui.get_conn()
ui.page_header("Data Validation",
               "Automated screening of every stored measurement, with documented reasons and audited review decisions.")
ui.synthetic_banner(conn)

c1, c2 = st.columns([1, 4])
if c1.button("Run validation now", type="primary", width="stretch"):
    res = run_validation(conn)
    st.session_state["val_msg"] = (f"Validation complete: {res['detected']} conditions detected, "
                                   f"{res['added']} new flags, {res['cleared']} cleared, "
                                   f"{res['open']} open flags.")
if msg := st.session_state.pop("val_msg", None):
    c2.success(msg)
else:
    c2.caption("Validation also runs automatically whenever measurements, limits or reviews change. "
               "Flagged data is never deleted or modified automatically.")

open_flags = db.list_flags(conn, status="Open")
k = st.columns(4)
with k[0]:
    ui.kpi("Open flags", len(open_flags), attention=len(open_flags) > 0)
with k[1]:
    ui.kpi("Measurements requiring review",
           open_flags["measurement_id"].nunique() if not open_flags.empty else 0)
for col, sev in zip(k[2:], ["High", "Medium"]):
    with col:
        n = int((open_flags["severity"] == sev).sum()) if not open_flags.empty else 0
        ui.kpi(f"{sev} severity", n, "open flags", attention=n > 0)

tab_review, tab_hist, tab_audit, tab_rules = st.tabs(
    ["Open flags & review", "Resolved and cleared flags", "Audit trail", "Validation rules"])

# ---------------------------------------------------------------- review
with tab_review:
    with st.container(border=True):
        f1, f2, f3, f4 = st.columns(4)
        sev = f1.multiselect("Severity", ["High", "Medium", "Low"], placeholder="All", key="v_sev")
        ftype = f2.multiselect("Flag type", list(FLAG_TYPES), format_func=FLAG_TYPES.get,
                               placeholder="All", key="v_type")
        fcat = f3.multiselect("Fluid category", FLUID_CATEGORIES, placeholder="All", key="v_cat")
        presel = st.session_state.pop("val_sample", None)
        sample_opts = sorted(open_flags["sample_id"].unique()) if not open_flags.empty else []
        fs = f4.multiselect("Sample", sample_opts, default=[presel] if presel in sample_opts else None,
                            placeholder="All", key="v_sample")
    view = open_flags
    if sev:
        view = view[view["severity"].isin(sev)]
    if ftype:
        view = view[view["flag_type"].isin(ftype)]
    if fcat:
        view = view[view["fluid_category"].isin(fcat)]
    if fs:
        view = view[view["sample_id"].isin(fs)]

    include_reviewed = st.toggle("Also list reviewed measurements (to revise a decision or reinstate an "
                                 "excluded record)", key="v_reviewed")
    reviewed = db.list_measurements(conn)
    reviewed = reviewed[reviewed["review_status"] != "Unreviewed"]
    if view.empty and not (include_reviewed and not reviewed.empty):
        ui.empty_state("No open flags match the current filters.")
    else:
        table = pd.DataFrame({
            "Measurement": view["measurement_id"], "Sample": view["sample_id"],
            "Category": view["fluid_category"], "Parameter": view["parameter"],
            "Entered": view["raw_value"].fillna("(blank)"), "Unit": view["unit"],
            "Flag": view["flag_type"].map(FLAG_TYPES), "Severity": view["severity"],
            "Reason": view["reason"], "Detected": view["detected_at"],
        })
        st.caption(f"{len(view)} open flag(s) on {view['measurement_id'].nunique()} measurement(s). "
                   "Select a row to review that measurement.")
        ev = st.dataframe(table, hide_index=True, width="stretch", height=330, on_select="rerun",
                          selection_mode="single-row", key="flag_table",
                          column_config={"Reason": st.column_config.TextColumn(width="large")})
        sel = ev.selection.rows if ev and ev.selection else []
        mids = list(dict.fromkeys(view["measurement_id"].tolist()))
        if include_reviewed:
            mids += [i for i in reviewed["measurement_id"].tolist() if i not in mids]
        default_mid = int(table.iloc[sel[0]]["Measurement"]) if sel else mids[0]
        lookup = pd.concat([view[["measurement_id", "sample_id", "parameter", "raw_value", "unit"]],
                            reviewed[["measurement_id", "sample_id", "parameter", "raw_value", "unit"]]]
                           ).drop_duplicates("measurement_id").set_index("measurement_id")
        ui.section("Review a measurement")
        mid = st.selectbox(
            "Measurement under review", mids, index=mids.index(default_mid),
            format_func=lambda i: f"#{i} — {lookup.at[i, 'sample_id']} {lookup.at[i, 'parameter']}: "
                                  f"{lookup.at[i, 'raw_value'] or '(blank)'} {lookup.at[i, 'unit'] or ''}",
            key="review_mid")
        m = db.get_measurement(conn, mid)
        mflags = open_flags[open_flags["measurement_id"] == mid]
        left, right = st.columns([1, 1.2])
        with left:
            st.markdown(f"**{m['sample_id']} — {m['parameter']}** ({m['fluid_category']})")
            st.dataframe(pd.DataFrame({
                "Field": ["Entered value (original)", "Current value", "Unit", "Measured at", "Method",
                          "Analyst", "Source", "Review status", "Comments"],
                "Value": [m["raw_value"] or "(blank)", "—" if m["value"] is None else f"{m['value']:.6g}",
                          m["unit"] or "—", m["measured_at"] or "—", m["method"] or "—",
                          m["analyst_id"] or "—", m["source"], m["review_status"], m["comments"] or "—"],
            }), hide_index=True, width="stretch")
            st.markdown("**Why it was flagged**")
            for r in mflags.itertuples(index=False):
                st.markdown(f"- **{FLAG_TYPES[r.flag_type]}** ({r.severity}): {r.reason}")
            if mflags.empty:
                st.caption(f"No open flags. Current review status: {m['review_status']}"
                           + (f" (excluded from: {m['excluded_scope']})" if m["excluded_scope"] else "")
                           + (f". Note: {m['review_note']}" if m["review_note"] else ""))
        with right:
            action = st.radio("Decision", REVIEW_ACTIONS, horizontal=True, key=f"act_{mid}",
                              help="Confirm: the value is correct as recorded. Correct: enter a revised value "
                                   "(original kept in the audit trail). Retain: keep the value with a documented "
                                   "explanation. Exclude: keep the record but leave it out of selected analyses. "
                                   "Reinstate: return an excluded/reviewed record to unreviewed.")
            with st.form(f"review_{mid}"):
                revised_value = revised_unit = scope = None
                if action == "Correct":
                    c1, c2 = st.columns(2)
                    revised_value = c1.text_input("Revised value",
                                                  "" if m["value"] is None else format(m["value"], ".15g"))
                    units = PARAMETERS[m["parameter"]].units
                    revised_unit = c2.selectbox("Revised unit", units,
                                                index=units.index(m["unit"]) if m["unit"] in units else 0)
                elif action == "Exclude from analysis":
                    scope = st.selectbox("Exclude from", EXCLUSION_SCOPES,
                                         help="The record stays in the database and in the audit trail.")
                reason = st.text_area("Reason / explanation *", height=80,
                                      placeholder="e.g. Re-measured on calibrated meter; transcription error "
                                                  "confirmed against bench sheet.")
                reviewer = st.text_input("Reviewer ID")
                submit = st.form_submit_button("Record decision", type="primary")
            if submit:
                try:
                    if action == "Correct" and revised_unit == m["unit"]:
                        revised_unit = None
                    out = review_measurement(conn, mid, action, reason, reviewer, revised_value,
                                             revised_unit, scope)
                    st.session_state["val_msg"] = (f"Measurement #{mid}: '{action}' recorded; "
                                                   f"{out['flags_resolved']} flag(s) resolved. Audit entry written.")
                    st.rerun()
                except db.FluidIQError as exc:
                    ui.show_error(exc)

# ---------------------------------------------------------------- history
with tab_hist:
    hist = db.list_flags(conn, status=None, include_superseded=True)
    hist = hist[hist["status"] != "Open"] if not hist.empty else hist
    if hist.empty:
        ui.empty_state("No flags have been resolved or cleared yet.")
    else:
        st.dataframe(pd.DataFrame({
            "Flag ID": hist["flag_id"], "Measurement": hist["measurement_id"], "Sample": hist["sample_id"],
            "Parameter": hist["parameter"], "Flag": hist["flag_type"].map(FLAG_TYPES),
            "Severity": hist["severity"], "Status": hist["status"],
            "Superseded": hist["superseded"].astype(bool), "Reason": hist["reason"],
            "Resolution": hist["resolution"], "Resolved at": hist["resolved_at"],
        }), hide_index=True, width="stretch", height=450)
        st.caption("Resolved = closed by a review decision. Cleared = the condition was no longer detected "
                   "(e.g. after a correction or a limit change). Superseded = the value later changed, so the "
                   "decision no longer applies to the current value.")

# ---------------------------------------------------------------- audit
with tab_audit:
    c1, c2 = st.columns([1, 3])
    et = c1.selectbox("Record type", ["All", "measurement", "sample", "reference_limit", "system"])
    audit = db.list_audit(conn, None if et == "All" else et)
    st.caption(f"{len(audit)} audit entries. The audit log is append-only: the database rejects any "
               "attempt to modify or delete an entry.")
    st.dataframe(audit[["audit_id", "timestamp", "entity_type", "entity_id", "action", "field_name",
                        "original_value", "revised_value", "reason", "performed_by"]].rename(columns={
        "audit_id": "ID", "timestamp": "Timestamp", "entity_type": "Record type", "entity_id": "Record",
        "action": "Action", "field_name": "Field", "original_value": "Original value",
        "revised_value": "Revised value", "reason": "Reason", "performed_by": "By"}),
        hide_index=True, width="stretch", height=480)

# ---------------------------------------------------------------- rules
with tab_rules:
    st.markdown(f"""
| Check | Severity | What it detects |
|---|---|---|
| Missing value | High | A measurement row with no value recorded. |
| Invalid numeric entry | High | Entries that are not numbers (e.g. `N/A`, `8..1`) or censored results such as `<0.5`. |
| Physically implausible value | High | Values outside scientifically justified bounds (table below). |
| Inconsistent / unrecognised unit | Medium | Missing unit, or a unit FluidIQ cannot convert for that parameter (e.g. `ppm` for chloride). |
| Non-standard unit | Low | A valid alternative unit (e.g. g/cm³). Values are converted only for comparison; stored values are unchanged. |
| Duplicate measurement | Medium | Same sample, parameter, date/time and value as an earlier record. |
| Conflicting replicate | Low | Same sample, parameter and date/time but different values. |
| Above / below configured limit | Medium | Outside the active user-configured reference range for the fluid category. |
| Statistical outlier | Low/Medium | Robust modified z-score (median/MAD) beyond ±{OUTLIER_Z_THRESHOLD} within a fluid category and parameter; only run when at least {OUTLIER_MIN_N} usable values exist. |
| Parameter not typical for category | Low | E.g. turbidity recorded on a drilling fluid — verify parameter and category. |
| Missing measurement date | Low | No measurement date/time recorded. |
""")
    ui.section("Physical plausibility bounds")
    st.dataframe(pd.DataFrame([
        {"Parameter": p, "Standard unit": s.canonical_unit, "Plausible minimum": s.plausible_min,
         "Plausible maximum": s.plausible_max, "Basis": s.plausibility_basis}
        for p, s in PARAMETERS.items()]), hide_index=True, width="stretch")
    st.caption("Plausibility bounds are broad screening limits chosen for the fluid types in scope. They are "
               "not specifications. A flagged value may still be correct and can be confirmed or retained.")
