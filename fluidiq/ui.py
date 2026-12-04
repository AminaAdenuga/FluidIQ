"""Shared Streamlit UI helpers: connection, styling, page chrome, chart theme."""
from __future__ import annotations

import html
import sqlite3
from datetime import date

import pandas as pd
import plotly.graph_objects as go
import plotly.io as pio
import streamlit as st

from . import database as db
from .config import (
    APP_FULL_NAME,
    APP_NAME,
    CATEGORY_COLOURS,
    FLUID_CATEGORIES,
    PROTOTYPE_DISCLAIMER,
    PUBLIC_DEMO_NOTICE,
    SYNTHETIC_LABEL,
    is_public_demo,
)

NAVY = "#0B1F3A"
NAVY_2 = "#14315A"
TEAL = "#0F766E"
TEAL_LIGHT = "#2DD4BF"
INK = "#191919"
INK_2 = "#5B6B7F"
GRID = "#E7E7E7"

STATUS_COLOURS = {"High": "#dc3c3d", "Medium": "#f18a59", "Low": "#fbb315"}

ORIGIN_OPTIONS = {"All records": "all", "User data only": "user", "Demonstration data only": "demo"}


def get_conn() -> sqlite3.Connection:
    """One SQLite connection per browser session.

    In public demo mode an empty database is seeded with the synthetic dataset,
    because hosted storage is temporary and resets on restart.
    """
    if "conn" not in st.session_state:
        conn = db.get_connection()
        if is_public_demo() and db.table_counts(conn)["samples"] == 0:
            from .demo_data import load_demo_data
            try:
                load_demo_data(conn, performed_by="public-demo-autoload")
            except db.FluidIQError:
                pass  # another session loaded it first
        st.session_state["conn"] = conn
    return st.session_state["conn"]


CSS = f"""
<style>
:root {{ --fiq-navy: {NAVY}; --fiq-teal: {TEAL}; }}
html, body, [class*="css"] {{ font-family: "Segoe UI", "Inter", system-ui, -apple-system, sans-serif; }}
.block-container {{ padding-top: 1.4rem; padding-bottom: 3rem; max-width: 1400px; }}
h1, h2, h3 {{ color: {NAVY}; letter-spacing: -0.01em; }}
.fiq-header {{
  background: linear-gradient(100deg, {NAVY} 0%, {NAVY_2} 70%, #17406b 100%);
  border-bottom: 3px solid {TEAL};
  color: #fff; padding: 18px 24px 16px; border-radius: 10px; margin-bottom: 18px;
}}
.fiq-header .eyebrow {{ font-size: 0.72rem; letter-spacing: .14em; text-transform: uppercase;
  color: {TEAL_LIGHT}; font-weight: 600; }}
.fiq-header h1 {{ color: #fff; font-size: 1.65rem; margin: 2px 0 2px; padding: 0; font-weight: 650; }}
.fiq-header p {{ color: #C8D5E5; margin: 0; font-size: .92rem; }}
.fiq-kpi {{ background: #fff; border: 1px solid #DDE4EC; border-left: 4px solid {TEAL};
  border-radius: 8px; padding: 12px 14px 10px; min-height: 118px; }}
.fiq-kpi .label {{ color: {INK_2}; font-size: .74rem; text-transform: uppercase; letter-spacing: .06em;
  font-weight: 600; }}
.fiq-kpi .value {{ color: {NAVY}; font-size: 1.75rem; font-weight: 700; line-height: 1.2; }}
.fiq-kpi .note {{ color: {INK_2}; font-size: .75rem; }}
.fiq-kpi .value.text {{ font-size: 1.15rem; padding: 6px 0 4px; }}
.fiq-kpi.attention {{ border-left-color: #f18a59; }}
.fiq-banner {{ background: #FFF4E5; border: 1px solid #F1C27D; color: #7A4100; border-radius: 6px;
  padding: 8px 12px; font-size: .82rem; font-weight: 600; margin-bottom: 12px; }}
.fiq-note {{ background: #EEF6F5; border-left: 3px solid {TEAL}; color: #18403C; border-radius: 4px;
  padding: 9px 12px; font-size: .86rem; margin: 6px 0 12px; }}
.fiq-card {{ background: #fff; border: 1px solid #DDE4EC; border-radius: 8px; padding: 14px 16px; }}
.fiq-card h4 {{ margin: 0 0 6px; color: {NAVY}; font-size: .95rem; }}
.fiq-obs li {{ margin-bottom: 4px; font-size: .9rem; }}
.fiq-badge {{ display: inline-block; padding: 1px 8px; border-radius: 10px; font-size: .74rem;
  font-weight: 600; border: 1px solid; }}
.fiq-section {{ color: {NAVY}; font-weight: 650; font-size: 1.02rem; margin: 10px 0 4px;
  border-bottom: 1px solid #DDE4EC; padding-bottom: 4px; }}
[data-testid="stSidebar"] .fiq-brand {{ padding: 4px 4px 14px; border-bottom: 1px solid rgba(255,255,255,.12);
  margin-bottom: 10px; }}
[data-testid="stSidebar"] .fiq-brand .name {{ font-size: 1.45rem; font-weight: 700; color: #fff; }}
[data-testid="stSidebar"] .fiq-brand .name span {{ color: {TEAL_LIGHT}; }}
[data-testid="stSidebar"] .fiq-brand .sub {{ font-size: .72rem; color: #A9BBD1; line-height: 1.3; }}
[data-testid="stSidebar"] .fiq-foot {{ font-size: .7rem; color: #8FA3BC; margin-top: 18px; line-height: 1.4; }}
[data-testid="stMetricValue"] {{ color: {NAVY}; }}
div[data-testid="stTabs"] button p {{ font-weight: 600; }}
</style>
"""


def apply_style() -> None:
    st.markdown(CSS, unsafe_allow_html=True)
    _register_plotly_template()


def page_header(title: str, subtitle: str, eyebrow: str = APP_NAME) -> None:
    st.markdown(
        f"""<div class="fiq-header"><div class="eyebrow">{html.escape(eyebrow)}</div>
        <h1>{html.escape(title)}</h1><p>{html.escape(subtitle)}</p></div>""",
        unsafe_allow_html=True,
    )


def synthetic_banner(conn: sqlite3.Connection) -> None:
    if db.demo_data_present(conn):
        st.markdown(
            f'<div class="fiq-banner">Demonstration records present (IDs starting DEMO-): '
            f'{html.escape(SYNTHETIC_LABEL)}</div>', unsafe_allow_html=True)


def public_demo_notice() -> None:
    """Shown at the top of every page when running as a shared public demo."""
    if is_public_demo():
        st.markdown(f'<div class="fiq-banner" style="background:#EEF3F8;border-color:#9FB3CC;color:#14315A">'
                    f'{html.escape(PUBLIC_DEMO_NOTICE)}</div>', unsafe_allow_html=True)


def note(text: str) -> None:
    st.markdown(f'<div class="fiq-note">{html.escape(text)}</div>', unsafe_allow_html=True)


def section(title: str) -> None:
    st.markdown(f'<div class="fiq-section">{html.escape(title)}</div>', unsafe_allow_html=True)


def kpi(label: str, value: object, note_text: str = "", attention: bool = False) -> None:
    cls = "fiq-kpi attention" if attention else "fiq-kpi"
    vcls = "value" if isinstance(value, (int, float)) or str(value).replace(",", "").isdigit() else "value text"
    st.markdown(
        f"""<div class="{cls}"><div class="label">{html.escape(label)}</div>
        <div class="{vcls}">{html.escape(str(value))}</div>
        <div class="note">{html.escape(note_text) or '&nbsp;'}</div></div>""",
        unsafe_allow_html=True,
    )


def disclaimer() -> None:
    st.caption(PROTOTYPE_DISCLAIMER)


def sidebar_brand() -> None:
    st.sidebar.markdown(
        f"""<div class="fiq-brand"><div class="name">Fluid<span>IQ</span></div>
        <div class="sub">{html.escape(APP_FULL_NAME)}</div></div>""",
        unsafe_allow_html=True,
    )


def sidebar_footer() -> None:
    st.sidebar.markdown(
        """<div class="fiq-foot">Portfolio prototype by Aminat Adenuga.<br>
        Not a certified LIMS. Local data only.</div>""",
        unsafe_allow_html=True,
    )


# --------------------------------------------------------------------------
# Charts
# --------------------------------------------------------------------------

def _register_plotly_template() -> None:
    if "fluidiq" in pio.templates:
        return
    t = go.layout.Template()
    t.layout = go.Layout(
        font=dict(family="Segoe UI, Inter, system-ui, sans-serif", color=INK, size=12),
        paper_bgcolor="#FFFFFF", plot_bgcolor="#FFFFFF",
        colorway=list(CATEGORY_COLOURS.values()),
        margin=dict(l=10, r=10, t=44, b=20),
        title=dict(font=dict(size=14, color=NAVY), x=0, xanchor="left"),
        xaxis=dict(showgrid=False, linecolor="#BFC8D3", ticks="outside", tickcolor="#BFC8D3",
                   tickfont=dict(color=INK_2), title=dict(font=dict(color=INK_2))),
        yaxis=dict(gridcolor=GRID, zeroline=False, linecolor="#BFC8D3",
                   tickfont=dict(color=INK_2), title=dict(font=dict(color=INK_2))),
        legend=dict(font=dict(color=INK_2), orientation="h", yanchor="top", y=-0.22, x=0, title=dict(text="")),
        hoverlabel=dict(bgcolor="#FFFFFF", bordercolor="#BFC8D3", font=dict(color=INK)),
        bargap=0.25,
    )
    t.data.bar = [go.Bar(marker=dict(line=dict(color="#FFFFFF", width=1.5)))]
    t.data.scatter = [go.Scatter(line=dict(width=2), marker=dict(size=8, line=dict(color="#FFFFFF", width=1)))]
    pio.templates["fluidiq"] = t
    pio.templates.default = "plotly_white+fluidiq"


def category_colour_map() -> dict[str, str]:
    return dict(CATEGORY_COLOURS)


def chart(fig: go.Figure, height: int = 360) -> None:
    fig.update_layout(height=height, legend_title_text="")
    st.plotly_chart(fig, width="stretch", config={"displaylogo": False})


def empty_state(message: str) -> None:
    st.markdown(f'<div class="fiq-card" style="color:{INK_2}">{html.escape(message)}</div>',
                unsafe_allow_html=True)


# --------------------------------------------------------------------------
# Common filters
# --------------------------------------------------------------------------

def date_range_filter(key: str, default_from: date | None, default_to: date | None,
                      label: str = "Date range") -> tuple[date | None, date | None]:
    if default_from is None or default_to is None:
        default_from = default_to = date.today()
    val = st.date_input(label, value=(default_from, default_to), key=key, format="YYYY-MM-DD")
    if isinstance(val, (tuple, list)):
        if len(val) == 2:
            return val[0], val[1]
        if len(val) == 1:
            return val[0], None
        return None, None
    return val, val


def data_bounds(conn: sqlite3.Connection) -> tuple[date | None, date | None]:
    row = conn.execute(
        """SELECT MIN(d), MAX(d) FROM (
             SELECT substr(COALESCE(m.measured_at, s.analysis_date, s.collection_date), 1, 10) AS d
             FROM measurements m JOIN samples s ON s.sample_id = m.sample_id
             UNION ALL SELECT COALESCE(collection_date, substr(created_at, 1, 10)) FROM samples)
           WHERE d IS NOT NULL"""
    ).fetchone()
    if not row or not row[0]:
        return None, None
    return date.fromisoformat(row[0]), date.fromisoformat(row[1])


def category_filter(key: str, label: str = "Fluid category") -> list[str]:
    return st.multiselect(label, FLUID_CATEGORIES, key=key, placeholder="All categories")


def origin_filter(key: str) -> str:
    choice = st.selectbox("Data origin", list(ORIGIN_OPTIONS), key=key)
    return ORIGIN_OPTIONS[choice]


def sample_label(row: pd.Series | dict) -> str:
    return f"{row['sample_id']} — {row['sample_name']}"


def go_to_profile(sample_id: str) -> None:
    st.session_state["profile_sample"] = sample_id
    st.switch_page("views/sample_profile.py")


def show_error(exc: Exception) -> None:
    if isinstance(exc, db.FluidIQError):
        st.error(str(exc))
    else:
        st.error(f"Unexpected error: {exc}")
