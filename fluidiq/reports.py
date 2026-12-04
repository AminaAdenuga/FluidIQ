"""PDF and CSV report generation.

Reports are technical summaries of recorded data. They are explicitly *not*
certified laboratory certificates and carry a limitations statement.
"""
from __future__ import annotations

import io
import sqlite3
from datetime import datetime
from xml.sax.saxutils import escape

import pandas as pd
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from . import database as db
from .analysis import sample_measurements_with_status, sample_observations
from .config import (
    APP_FULL_NAME,
    APP_NAME,
    APP_VERSION,
    DEVELOPER,
    FLAG_TYPES,
    PROTOTYPE_DISCLAIMER,
    SYNTHETIC_LABEL,
)
from .importer import to_safe_csv
from .units import format_value

NAVY = colors.HexColor("#0B1F3A")
TEAL = colors.HexColor("#0F766E")
LIGHT = colors.HexColor("#EEF3F8")
GRID = colors.HexColor("#C9D3DF")
WARN_BG = colors.HexColor("#FFF4E5")

# Characters outside the WinAnsi encoding of the built-in PDF fonts.
_PDF_REPLACEMENTS = {"≥": ">=", "≤": "<=", "ρ": "rho", "−": "-", "±": "+/-", "→": "->", "μ": "µ"}


def _t(text: object) -> str:
    """Prepare arbitrary text for a ReportLab Paragraph."""
    if text is None or (isinstance(text, float) and pd.isna(text)):
        return "—"
    s = str(text)
    for k, v in _PDF_REPLACEMENTS.items():
        s = s.replace(k, v)
    return escape(s)


def _present(v: object) -> bool:
    """True for a non-empty, non-missing value (pandas NaN/None are missing)."""
    return v is not None and not (isinstance(v, float) and pd.isna(v)) and str(v).strip() != ""


def _styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle("title", parent=base["Title"], fontName="Helvetica-Bold",
                                fontSize=17, textColor=NAVY, alignment=TA_LEFT, spaceAfter=2),
        "subtitle": ParagraphStyle("subtitle", parent=base["Normal"], fontSize=9,
                                   textColor=colors.HexColor("#4A5A6E"), spaceAfter=8),
        "h2": ParagraphStyle("h2", parent=base["Heading2"], fontName="Helvetica-Bold", fontSize=12,
                             textColor=NAVY, spaceBefore=10, spaceAfter=4),
        "h3": ParagraphStyle("h3", parent=base["Heading3"], fontName="Helvetica-Bold", fontSize=10,
                             textColor=TEAL, spaceBefore=8, spaceAfter=3),
        "body": ParagraphStyle("body", parent=base["Normal"], fontSize=8.5, leading=11),
        "cell": ParagraphStyle("cell", parent=base["Normal"], fontSize=7.5, leading=9.2),
        "cellb": ParagraphStyle("cellb", parent=base["Normal"], fontName="Helvetica-Bold",
                                fontSize=7.5, leading=9.2, textColor=colors.white),
        "small": ParagraphStyle("small", parent=base["Normal"], fontSize=7, leading=9,
                                textColor=colors.HexColor("#4A5A6E")),
        "banner": ParagraphStyle("banner", parent=base["Normal"], fontName="Helvetica-Bold",
                                 fontSize=8.5, leading=11, textColor=colors.HexColor("#8A4B00")),
    }


def _table(header: list[str], rows: list[list[object]], widths: list[float], st) -> Table:
    data = [[Paragraph(_t(h), st["cellb"]) for h in header]]
    for r in rows:
        data.append([Paragraph(_t(c), st["cell"]) for c in r])
    t = Table(data, colWidths=widths, repeatRows=1)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), NAVY),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT]),
        ("GRID", (0, 0), (-1, -1), 0.4, GRID),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    return t


def _kv_table(pairs: list[tuple[str, object]], st, width: float) -> Table:
    half = (len(pairs) + 1) // 2
    left, right = pairs[:half], pairs[half:]
    rows = []
    for i in range(half):
        row = [Paragraph(f"<b>{_t(left[i][0])}</b>", st["cell"]), Paragraph(_t(left[i][1]), st["cell"])]
        if i < len(right):
            row += [Paragraph(f"<b>{_t(right[i][0])}</b>", st["cell"]), Paragraph(_t(right[i][1]), st["cell"])]
        else:
            row += ["", ""]
        rows.append(row)
    w = width / 2
    t = Table(rows, colWidths=[w * 0.38, w * 0.62, w * 0.38, w * 0.62])
    t.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.5, GRID),
        ("INNERGRID", (0, 0), (-1, -1), 0.3, GRID),
        ("BACKGROUND", (0, 0), (0, -1), LIGHT),
        ("BACKGROUND", (2, 0), (2, -1), LIGHT),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    return t


def _page_decorations(generated: str):
    def draw(canvas, doc):
        w, h = A4
        canvas.saveState()
        canvas.setFillColor(NAVY)
        canvas.rect(0, h - 18 * mm, w, 18 * mm, stroke=0, fill=1)
        canvas.setFillColor(TEAL)
        canvas.rect(0, h - 19.2 * mm, w, 1.2 * mm, stroke=0, fill=1)
        canvas.setFillColor(colors.white)
        canvas.setFont("Helvetica-Bold", 15)
        canvas.drawString(15 * mm, h - 11.5 * mm, APP_NAME)
        canvas.setFont("Helvetica", 7.5)
        canvas.drawString(37 * mm, h - 11.3 * mm, APP_FULL_NAME)
        canvas.drawRightString(w - 15 * mm, h - 11.3 * mm, "Technical data report")
        canvas.setFillColor(colors.HexColor("#4A5A6E"))
        canvas.setFont("Helvetica", 6.8)
        canvas.drawString(15 * mm, 10 * mm,
                          f"Generated {generated} | {APP_NAME} v{APP_VERSION} portfolio prototype | "
                          "Not a certified laboratory certificate")
        canvas.drawRightString(w - 15 * mm, 10 * mm, f"Page {doc.page}")
        canvas.setStrokeColor(GRID)
        canvas.line(15 * mm, 13 * mm, w - 15 * mm, 13 * mm)
        canvas.restoreState()
    return draw


def build_sample_report_pdf(conn: sqlite3.Connection, sample_ids: list[str],
                            prepared_by: str | None = None) -> bytes:
    """Build a PDF report for one or more samples. Returns PDF bytes."""
    if not sample_ids:
        raise db.InputError("Select at least one sample for the report.")
    samples = [db.get_sample(conn, s) for s in sample_ids]
    missing = [s for s, rec in zip(sample_ids, samples) if rec is None]
    if missing:
        raise db.RecordNotFoundError(f"Unknown sample(s): {', '.join(missing)}")
    st = _styles()
    generated = datetime.now().strftime("%Y-%m-%d %H:%M")
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm,
                            topMargin=26 * mm, bottomMargin=18 * mm,
                            title=f"{APP_NAME} sample report", author=prepared_by or APP_NAME,
                            subject="Fluid sample technical data report")
    width = A4[0] - 30 * mm
    story: list = []
    story.append(Paragraph("Fluid Sample Technical Data Report", st["title"]))
    story.append(Paragraph(
        _t(f"Samples: {', '.join(s['sample_id'] for s in samples)} | Generated: {generated}"
           + (f" | Prepared by: {prepared_by}" if prepared_by else "")), st["subtitle"]))
    if any(s["is_demo"] for s in samples):
        banner = Table([[Paragraph(_t(SYNTHETIC_LABEL), st["banner"])]], colWidths=[width])
        banner.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), WARN_BG),
                                    ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#E0A040"))]))
        story += [banner, Spacer(1, 6)]

    for idx, s in enumerate(samples):
        if idx:
            story.append(PageBreak())
        story += _sample_section(conn, s, st, width)

    story.append(Paragraph("Limitations", st["h2"]))
    for line in [
        PROTOTYPE_DISCLAIMER,
        "Status labels describe the position of a recorded value relative to a user-configured "
        "reference range. They are not statements of compliance, fitness for purpose, safety or "
        "suitability for discharge.",
        "Limits marked as synthetic are demonstration values created for this prototype and are not "
        "regulatory or contractual requirements.",
        "Automated observations and validation flags are screening aids derived from the stored records; "
        "they do not replace review by a qualified analyst or engineer.",
        "Values are reported as recorded. Converted values (if any) are used only for comparison.",
    ]:
        story.append(Paragraph("• " + _t(line), st["body"]))
    story.append(Spacer(1, 4))
    story.append(Paragraph(_t(f"Report generated by {APP_NAME} (developed by {DEVELOPER}). "
                              "This document is not a certified laboratory certificate of analysis."),
                           st["small"]))
    doc.build(story, onFirstPage=_page_decorations(generated), onLaterPages=_page_decorations(generated))
    return buf.getvalue()


def _sample_section(conn: sqlite3.Connection, s: dict, st, width: float) -> list:
    out: list = []
    out.append(Paragraph(_t(f"Sample {s['sample_id']} — {s['sample_name']}"), st["h2"]))
    if s["is_demo"]:
        out.append(Paragraph(_t(SYNTHETIC_LABEL), st["banner"]))
    out.append(Paragraph("Sample information", st["h3"]))
    out.append(_kv_table([
        ("Sample ID", s["sample_id"]), ("Sample name", s["sample_name"]),
        ("Fluid category", s["fluid_category"]), ("Sample source", s["sample_source"]),
        ("Collection location", s["collection_location"]), ("Collection date", s["collection_date"]),
        ("Collection time", s["collection_time"]), ("Analysis date", s["analysis_date"]),
        ("Analyst", s["analyst_id"]), ("Description", s["description"]),
    ], st, width))

    meas = sample_measurements_with_status(conn, s["sample_id"])
    excluded = meas[meas["excluded_scope"].isin(["All analyses", "Reports"])] if not meas.empty else meas
    meas_r = meas.drop(excluded.index) if not meas.empty else meas
    out.append(Paragraph("Measurement results", st["h3"]))
    if meas_r.empty:
        out.append(Paragraph("No measurements recorded for this sample.", st["body"]))
    else:
        rows = []
        for r in meas_r.itertuples(index=False):
            result = format_value(r.parameter, r.value) if pd.notna(r.value) else \
                (f"Not numeric: '{r.raw_value}'" if r.raw_value else "Missing")
            lim = r.limit_range + (" (synthetic)" if r.limit_synthetic else "") if r.limit_range != "—" else "—"
            rows.append([r.parameter, result, r.unit or "—", (r.measured_at or "—"), lim,
                         r.limit_status, r.review_status])
        out.append(_table(["Parameter", "Result", "Unit", "Measured", "Configured range",
                           "Range status", "Review"], rows,
                          [24 * mm, 20 * mm, 17 * mm, 24 * mm, 33 * mm, 33 * mm, width - 151 * mm], st))
    if not excluded.empty:
        out.append(Spacer(1, 3))
        out.append(Paragraph(_t(
            f"{len(excluded)} measurement(s) excluded from reports after review: " +
            "; ".join(f"{r.parameter} (#{r.measurement_id}) — {r.review_note if _present(r.review_note) else 'no note'}"
                      for r in excluded.itertuples(index=False))), st["small"]))

    flags = db.list_flags(conn, status=None, sample_ids=[s["sample_id"]])
    flags = flags[flags["status"] != "Cleared"] if not flags.empty else flags
    out.append(Paragraph("Validation flags", st["h3"]))
    if flags.empty:
        out.append(Paragraph("No validation flags recorded.", st["body"]))
    else:
        rows = [[f"#{r.measurement_id} {r.parameter}", FLAG_TYPES.get(r.flag_type, r.flag_type),
                 r.severity, r.status, r.reason + (f" | Resolution: {r.resolution}" if r.resolution else "")]
                for r in flags.itertuples(index=False)]
        out.append(_table(["Measurement", "Flag", "Severity", "Status", "Reason / resolution"], rows,
                          [28 * mm, 30 * mm, 15 * mm, 16 * mm, width - 89 * mm], st))

    out.append(Paragraph("Automated observations", st["h3"]))
    out.append(Paragraph("Generated from the recorded values; not an interpretation by an analyst.", st["small"]))
    for o in sample_observations(conn, s["sample_id"]):
        out.append(Paragraph("• " + _t(o), st["body"]))

    comments = []
    if s.get("comments"):
        comments.append(f"Sample: {s['comments']}")
    if not meas.empty:
        for r in meas.itertuples(index=False):
            if _present(r.comments):
                comments.append(f"{r.parameter} (#{r.measurement_id}): {r.comments}")
            if _present(r.review_note):
                comments.append(f"{r.parameter} (#{r.measurement_id}) review note: {r.review_note}")
    out.append(Paragraph("Comments", st["h3"]))
    if comments:
        for c in comments:
            out.append(Paragraph("• " + _t(c), st["body"]))
    else:
        out.append(Paragraph("No comments recorded.", st["body"]))

    hist = correction_history(conn, s["sample_id"])
    if not hist.empty:
        out.append(KeepTogether([
            Paragraph("Correction history", st["h3"]),
            _table(["Timestamp", "Record", "Action", "Field", "Original", "Revised", "Reason"],
                   hist[["timestamp", "record", "action", "field_name", "original_value",
                         "revised_value", "reason"]].values.tolist(),
                   [22 * mm, 22 * mm, 20 * mm, 24 * mm, 22 * mm, 22 * mm, width - 132 * mm], st),
        ]))
    return out


def correction_history(conn: sqlite3.Connection, sample_id: str) -> pd.DataFrame:
    """Audit entries that changed or reviewed the sample or its measurements."""
    sid = db.normalise_sample_id(sample_id)
    mids = [str(r[0]) for r in conn.execute(
        "SELECT measurement_id FROM measurements WHERE sample_id = ?", (sid,))]
    a = db.list_audit(conn, "measurement", mids)
    b = db.list_audit(conn, "sample", [sid])
    b = b[b["action"] != "CREATE"]
    hist = pd.concat([a, b], ignore_index=True)
    if hist.empty:
        return hist.assign(record=pd.Series(dtype=str))
    hist["record"] = [
        f"Measurement #{e}" if t == "measurement" else f"Sample {e}"
        for t, e in zip(hist["entity_type"], hist["entity_id"])
    ]
    return hist.sort_values("audit_id")


# --------------------------------------------------------------------------
# CSV reports
# --------------------------------------------------------------------------

def sample_results_csv(conn: sqlite3.Connection, sample_ids: list[str]) -> bytes:
    frames = []
    for sid in sample_ids:
        m = sample_measurements_with_status(conn, sid)
        m = m[~m["excluded_scope"].isin(["All analyses", "Reports"])]
        frames.append(m)
    df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    cols = ["sample_id", "sample_name", "fluid_category", "measurement_id", "parameter", "raw_value",
            "value", "unit", "measured_at", "method", "analyst_id", "limit_range", "limit_synthetic",
            "limit_status", "review_status", "review_note", "comments", "is_demo"]
    df = df[cols] if not df.empty else pd.DataFrame(columns=cols)
    return _with_header(df, any_demo=bool(df["is_demo"].any()) if not df.empty else False)


def _with_header(df: pd.DataFrame, any_demo: bool) -> bytes:
    """CSV with a leading comment-free note column so files remain machine-readable."""
    out = df.copy()
    if any_demo:
        out["data_notice"] = [SYNTHETIC_LABEL if d else "" for d in out["is_demo"]]
    return to_safe_csv(out)


def measurements_export_csv(df: pd.DataFrame) -> bytes:
    return _with_header(df, any_demo=bool(df["is_demo"].any()) if "is_demo" in df and not df.empty else False)
