"""Module C — Measurement entry, CSV import, editing and history."""
from __future__ import annotations

from datetime import date, datetime, time

import pandas as pd
import streamlit as st

from fluidiq import database as db, importer, ui
from fluidiq.config import APPLICABLE_PARAMETERS, PARAMETER_NAMES, PARAMETERS
from fluidiq.units import parse_numeric, to_canonical
from fluidiq.validation import run_validation

conn = ui.get_conn()
ui.page_header("Measurement Entry",
               "Record laboratory results manually or by CSV upload, then edit them with a full audit trail.")
ui.synthetic_banner(conn)

samples = db.list_samples(conn)
tab_manual, tab_csv, tab_edit, tab_hist = st.tabs(
    ["Manual entry", "CSV import", "Edit measurement", "Measurement history"])

labels = dict(zip(samples["sample_id"], samples.apply(ui.sample_label, axis=1))) if not samples.empty else {}

# ---------------------------------------------------------------- manual
with tab_manual:
    if samples.empty:
        ui.empty_state("Register a sample before recording measurements.")
    else:
        if msg := st.session_state.pop("entry_saved", None):
            st.success(msg)
        ids = samples["sample_id"].tolist()
        pre = st.session_state.get("entry_sample")
        sid = st.selectbox("Sample", ids, index=ids.index(pre) if pre in ids else 0,
                           format_func=labels.get, key="entry_sid")
        st.session_state["entry_sample"] = sid
        s = db.get_sample(conn, sid)
        typical = APPLICABLE_PARAMETERS[s["fluid_category"]]
        show_all = st.toggle("Show all parameters", value=False,
                             help=f"By default only parameters typical for {s['fluid_category']} are shown.")
        params = PARAMETER_NAMES if show_all else typical
        st.caption(f"{s['fluid_category']} — typical parameters: {', '.join(typical)}. "
                   "Leave a value blank to skip that parameter. Non-numeric entries such as '<0.5' "
                   "can be recorded deliberately; they are stored as entered and flagged for review.")
        c1, c2, c3, c4 = st.columns(4)
        mdate = c1.date_input("Measurement date", value=date.fromisoformat(s["analysis_date"])
                              if s["analysis_date"] else date.today(), format="YYYY-MM-DD", key="m_date")
        mtime = c2.time_input("Measurement time", value=time(9, 0), step=300, key="m_time")
        analyst = c3.text_input("Analyst identifier", value=s["analyst_id"] or "", key="m_analyst")
        method = c4.text_input("Method (optional)", key="m_method", placeholder="e.g. Glass electrode")

        grid_key = f"grid_{sid}_{show_all}"
        base = pd.DataFrame({
            "Parameter": params,
            "Value": [""] * len(params),
            "Unit": [PARAMETERS[p].canonical_unit for p in params],
            "Comments": [""] * len(params),
        })
        all_units = sorted({u for p in PARAMETERS.values() for u in p.units})
        edited = st.data_editor(
            base, key=grid_key, hide_index=True, width="stretch", num_rows="fixed",
            column_config={
                "Parameter": st.column_config.TextColumn(disabled=True),
                "Value": st.column_config.TextColumn(help="Numeric result as read from the instrument"),
                "Unit": st.column_config.SelectboxColumn(options=all_units, required=True,
                                                         help="Must be a unit valid for the parameter"),
                "Comments": st.column_config.TextColumn(),
            })
        entries = edited[edited["Value"].fillna("").astype(str).str.strip() != ""]
        problems, nonnumeric, dups = [], [], []
        when = datetime.combine(mdate, mtime).isoformat(sep=" ", timespec="minutes")
        existing = db.list_measurements(conn, sample_ids=[sid])
        for r in entries.itertuples(index=False):
            if r.Unit not in PARAMETERS[r.Parameter].units:
                problems.append(f"{r.Parameter}: unit '{r.Unit}' is not valid "
                                f"(use {', '.join(PARAMETERS[r.Parameter].units)}).")
            v, status = parse_numeric(r.Value)
            if status == "invalid":
                nonnumeric.append(f"{r.Parameter}: '{r.Value}'")
            cv = to_canonical(r.Parameter, v, r.Unit)
            if cv is not None and not existing.empty:
                same = existing[(existing["parameter"] == r.Parameter) & (existing["measured_at"] == when)
                                & (existing["canonical_value"].round(6) == round(cv, 6))]
                if not same.empty:
                    dups.append(f"{r.Parameter} {r.Value} {r.Unit} at {when} (existing #"
                                f"{same['measurement_id'].iloc[0]})")
        for p in problems:
            st.error(p)
        ok_nonnum = ok_dup = True
        if nonnumeric:
            st.warning("Non-numeric entries: " + "; ".join(nonnumeric))
            ok_nonnum = st.checkbox("Record these entries exactly as typed (they will be flagged as invalid "
                                    "numeric entries for review)", key="ack_nonnum")
        if dups:
            st.warning("Possible duplicates of existing records: " + "; ".join(dups))
            ok_dup = st.checkbox("These are intentional repeat entries — save anyway (they will be flagged "
                                 "as duplicates)", key="ack_dup")
        disabled = entries.empty or bool(problems) or not ok_nonnum or not ok_dup
        if st.button(f"Save {len(entries)} measurement(s)", type="primary", disabled=disabled):
            try:
                with db.transaction(conn):
                    for r in entries.itertuples(index=False):
                        db.add_measurement(conn, sid, r.Parameter, r.Value, r.Unit, when, method or None,
                                           analyst or None, r.Comments or None, source="manual", commit=False)
                summary = run_validation(conn)
                st.session_state["entry_saved"] = (
                    f"Saved {len(entries)} measurement(s) for {sid}. Validation re-run: "
                    f"{summary['open']} open flag(s) in the database.")
                st.session_state.pop(grid_key, None)
                st.rerun()
            except db.FluidIQError as exc:
                ui.show_error(exc)

# ---------------------------------------------------------------- CSV import
with tab_csv:
    c1, c2, c3 = st.columns(3)
    c1.download_button("Download measurement CSV template", importer.to_safe_csv(importer.measurement_template()),
                       "fluidiq_measurement_template.csv", "text/csv", width="stretch")
    c2.download_button("Download accepted units reference", importer.to_safe_csv(importer.units_reference()),
                       "fluidiq_units_reference.csv", "text/csv", width="stretch")
    ui.note("Required columns: sample_id, parameter, value, unit. Optional: measured_at (YYYY-MM-DD or "
            "YYYY-MM-DD HH:MM), method, analyst_id, comments. Samples must be registered first. Values are "
            "stored exactly as uploaded; questionable rows are imported and flagged, never altered. "
            "Rows referencing unknown samples or parameters are rejected and reported. Limit: 5 MB, 20 000 rows.")
    up = st.file_uploader("Upload measurement CSV", type=["csv"], key="meas_upload")
    if up is not None:
        try:
            raw = importer.read_csv_upload(up.getvalue(), up.name)
            preview = importer.prepare_measurement_import(conn, raw)
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Rows in file", len(preview.rows))
            m2.metric("Ready to import", preview.ready)
            m3.metric("With warnings", preview.warnings)
            m4.metric("Rejected", preview.rejected)
            st.dataframe(preview.rows, hide_index=True, width="stretch", height=320,
                         column_config={"duplicate_of_existing": st.column_config.CheckboxColumn("Dup. existing")})
            n_dup = int(preview.rows["duplicate_of_existing"].sum())
            skip = st.checkbox(f"Skip {n_dup} row(s) that duplicate existing database records",
                               value=False, disabled=n_dup == 0)
            who = st.text_input("Imported by (analyst ID)", key="imp_who")
            if st.button("Import accepted rows", type="primary", disabled=preview.ready == 0):
                res = importer.commit_measurement_import(conn, preview, up.name, skip, who or None)
                st.success(f"Imported {res['imported']} measurement(s) as batch {res['batch']}; "
                           f"{res['rejected']} row(s) rejected. Open validation flags: {res['open_flags']}.")
        except db.FluidIQError as exc:
            ui.show_error(exc)

# ---------------------------------------------------------------- edit
with tab_edit:
    if samples.empty:
        ui.empty_state("No samples registered yet.")
    else:
        ids = samples[samples["n_measurements"] > 0]["sample_id"].tolist()
        if not ids:
            ui.empty_state("No measurements recorded yet.")
        else:
            sid = st.selectbox("Sample", ids, format_func=labels.get, key="edit_m_sid")
            m = db.list_measurements(conn, sample_ids=[sid])
            mlabels = {r.measurement_id: f"#{r.measurement_id} {r.parameter}: {r.raw_value or '(blank)'} "
                                         f"{r.unit or ''} — {r.measured_at or 'no date'} [{r.review_status}]"
                       for r in m.itertuples(index=False)}
            mid = st.selectbox("Measurement", list(mlabels), format_func=mlabels.get, key="edit_mid")
            cur = db.get_measurement(conn, mid)
            ui.note("Edits never overwrite the originally entered value (kept as 'raw value'). Each changed "
                    "field is written to the audit trail with the original value, revised value, reason "
                    "and timestamp, and the measurement is re-validated.")
            with st.form(f"edit_meas_{mid}"):
                st.text_input("Originally entered value (read-only)", cur["raw_value"] or "(blank)", disabled=True)
                c1, c2, c3 = st.columns(3)
                val = c1.text_input("Value", "" if cur["value"] is None else format(cur["value"], ".15g"))
                units = list(PARAMETERS[cur["parameter"]].units)
                if cur["unit"] not in units:
                    units = [cur["unit"] or "(none)", *units]
                unit = c2.selectbox("Unit", units, index=units.index(cur["unit"] or "(none)"),
                                    help=None if cur["unit"] in PARAMETERS[cur["parameter"]].units
                                    else "The stored unit is not recognised; choose a valid unit to correct it.")
                when = c3.text_input("Measured at", cur["measured_at"] or "", help="YYYY-MM-DD HH:MM")
                c1, c2 = st.columns(2)
                method = c1.text_input("Method", cur["method"] or "")
                analyst_e = c2.text_input("Analyst", cur["analyst_id"] or "")
                comments = st.text_area("Comments", cur["comments"] or "", height=68)
                c1, c2 = st.columns([2, 1])
                reason = c1.text_input("Reason for change *")
                editor = c2.text_input("Edited by")
                go = st.form_submit_button("Save edit", type="primary")
            if go:
                changes = {"measured_at": when or None, "method": method,
                           "analyst_id": analyst_e, "comments": comments}
                if unit != (cur["unit"] or "(none)"):
                    changes["unit"] = unit
                if val.strip():
                    changes["value"] = val
                try:
                    with db.transaction(conn):
                        changed = db.update_measurement(conn, mid, changes, reason, editor or None, commit=False)
                    if changed:
                        run_validation(conn)
                        st.success(f"Updated {', '.join(changed)}; measurement re-validated.")
                    else:
                        st.info("No changes detected.")
                except db.FluidIQError as exc:
                    ui.show_error(exc)
            h = db.list_audit(conn, "measurement", [str(mid)])
            if not h.empty:
                ui.section("Audit trail for this measurement")
                st.dataframe(h[["timestamp", "action", "field_name", "original_value", "revised_value",
                                "reason", "performed_by"]], hide_index=True, width="stretch")

# ---------------------------------------------------------------- history
with tab_hist:
    c1, c2, c3 = st.columns(3)
    hs = c1.multiselect("Samples", samples["sample_id"].tolist() if not samples.empty else [],
                        placeholder="All samples", key="h_s")
    hp = c2.multiselect("Parameters", PARAMETER_NAMES, placeholder="All parameters", key="h_p")
    hsrc = c3.multiselect("Entry source", ["manual", "csv", "demo"], placeholder="All sources", key="h_src")
    h = db.list_measurements(conn, sample_ids=hs or None, parameters=hp or None)
    if hsrc:
        h = h[h["source"].isin(hsrc)]
    st.caption(f"{len(h)} measurement record(s).")
    st.dataframe(h[["measurement_id", "sample_id", "fluid_category", "parameter", "raw_value", "value", "unit",
                    "measured_at", "method", "analyst_id", "source", "import_batch", "review_status",
                    "excluded_scope", "created_at", "updated_at"]].sort_values("measurement_id", ascending=False),
                 hide_index=True, width="stretch", height=480,
                 column_config={"value": st.column_config.NumberColumn(format="%.4g")})
