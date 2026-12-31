"""Shared presentation for the operations dashboard."""

from __future__ import annotations

import time
from html import escape

import plotly.express as px
import plotly.graph_objects as go
import plotly.io as pio

from dashboard.risk_map import MAP_CSS

ACCENT = "#2b5a7a"
FONT = '"Source Sans Pro", "Source Sans 3", sans-serif'
BADGE_CSS = """
    .mesh-badge { display: inline-block; padding: 2px 6px; margin: 2px 4px 2px 0;
        border: 1px solid #cbd4dc; border-radius: 3px; font-size: 0.8rem;
        font-weight: 500; line-height: 1.5; white-space: nowrap; }
"""


def configure_charts() -> None:
    """Use the same quiet palette and typography for every Plotly chart."""
    template = go.layout.Template(pio.templates["plotly_white"].to_plotly_json())
    template.layout.update(
        font=dict(family=FONT, color="#263442", size=14),
        title=dict(font=dict(size=18)),
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        colorway=[ACCENT],
        xaxis=dict(gridcolor="#e5e9ed", zerolinecolor="#d5dce2"),
        yaxis=dict(gridcolor="#e5e9ed", zerolinecolor="#d5dce2"),
    )
    pio.templates["climate_mesh"] = template
    pio.templates.default = "climate_mesh"
    px.defaults.template = "climate_mesh"
    px.defaults.color_discrete_sequence = [ACCENT]


def band_html(band: str, colours: dict[str, str]) -> str:
    """A palette-aware marker with a band word for readers who cannot see colour."""
    colour = colours.get(str(band).split(" (")[0], "#697580")     # "WARNING (old data)"
    return (f'<span class="risk-band"><span class="band-dot" aria-hidden="true" '
            f'style="background:{colour}"></span>{escape(str(band))}</span>')


# The page is drawn every 2 seconds, on a slow Pi every few. One that is older than this is lost.
LOST_AFTER_S = 30


def lost_page_html(drawn_at: str, auto_refresh: bool) -> str:
    """A cover for the page, which the browser shows unless the next drawing comes in time.

    When the server was started again, or the connection was away for minutes, an
    open page belongs to nobody: it is never drawn again, and nobody can tell it
    so. Its "nothing to act on" would stand there through a flood. So every
    drawing brings the cover along, hidden, and the next one replaces it. The
    name of the animation is new each time, or the browser would count on from
    the first. A reader who switched Auto-refresh off gets a line, not a cover.
    """
    name = f"lost-{time.time_ns()}"
    place, words = (
        ("inset: 0;", "This page may be wrong now.</strong> It is renewed every few seconds, but nothing "
         f'has come since {drawn_at}. <a href="?" target="_self">Load the page again.</a> If '
         "nothing comes then, the dashboard is not running.")
        if auto_refresh else
        ("inset: auto 0 0 0;", f"This page is from {drawn_at}.</strong> Auto-refresh is switched off, "
         "so what has happened since is not shown."))
    return f"""<style>
        @keyframes {name} {{ to {{ visibility: visible; }} }}
        [data-testid="stElementContainer"]:has(.lost-page) {{ position: absolute; }}
        .lost-page {{ position: fixed; {place} z-index: 1000000; visibility: hidden;
            animation: {name} 1ms linear {LOST_AFTER_S}s forwards !important;
            display: flex; align-items: center; justify-content: center; padding: 1rem;
            background: var(--panel, #f1f4f6); color: var(--ink, #263442);
            border-top: 2px solid currentColor; font-size: 1.25rem; }}
        .lost-page div {{ max-width: 34em; }}
    </style><div class="lost-page" role="alert"><div><strong>{words}</div></div>"""


def dashboard_css(large_text: bool = False) -> str:
    """One style block, including the existing larger-text preference."""
    larger = """
        html { font-size: 120%; }
        [data-testid="stSidebar"] p, [data-testid="stSidebar"] label,
        [data-testid="stCaptionContainer"], [data-testid="stCaptionContainer"] p {
            font-size: 1rem;
        }
    """ if large_text else ""
    return """<style>
        .stApp { --soft: #536271; --panel: #f1f4f6; --ink: #263442;
            --accent: #2b5a7a; --mark: #2b5a7a; }
        @supports (color: light-dark(#000000, #ffffff)) { .stApp {
            --soft: light-dark(#536271, #aebac4); --panel: light-dark(#f1f4f6, #232c34);
            --ink: light-dark(#263442, #edf1f4); --accent: light-dark(#2b5a7a, #33698d);
            --mark: light-dark(#2b5a7a, #8fbfde); } }
        /* Streamlit's dark theme paints these red, which here would mean danger. */
        [data-testid="stBaseButton-primary"] { background: var(--accent) !important;
            border-color: var(--accent) !important; color: #ffffff !important; }
        [data-baseweb="tab"][aria-selected="true"] p { color: var(--mark); }
        [data-baseweb="tab-highlight"] { background: var(--mark) !important; }
        .block-container { padding-top: 2rem; padding-bottom: 2rem; max-width: 1500px; }
        h1 { font-size: 2rem !important; letter-spacing: -0.02em; }
        h2 { font-size: 1.35rem !important; }
        h3 { font-size: 1.1rem !important; }
        h1, h2, h3 { font-weight: 600 !important; padding-bottom: 0.45rem; }
        [data-testid="stVerticalBlock"] { gap: 0.85rem; }
        [data-testid="stMetricValue"] { font-size: 1.65rem; }
        [data-testid="stDecoration"] { display: none; }
        [data-testid="stCaptionContainer"], [data-testid="stCaptionContainer"] p {
            color: var(--soft) !important; opacity: 1; }
        [data-testid="stMarkdownContainer"] code, [data-testid="stCaptionContainer"] code {
            color: var(--ink); background: var(--panel); }
        [data-testid="stSidebar"] .block-container { padding-top: 1.5rem; }
        @media (min-width: 900px) {
            [data-testid="stSidebar"][aria-expanded="true"] {
                width: 370px !important; min-width: 370px !important; }
            [data-testid="stSidebarUserContent"] { padding-left: 1.1rem; padding-right: 1.1rem; }
            .block-container { padding-left: 3rem; padding-right: 3rem; } }
        [data-testid="stAlert"] { background: var(--panel); color: var(--ink); }
        [data-testid="stMarkdownContainer"] .act-title { font-size: 1.5rem; line-height: 1.25;
            font-weight: 600; letter-spacing: -0.01em; margin: 0 0 0.35rem; }
        [data-testid="stMarkdownContainer"] .act-source { margin: 0 0 0.6rem; }
        [data-testid="stMarkdownContainer"] .act-score { margin: 0 0 0.25rem; display: flex;
            flex-wrap: wrap; align-items: center; gap: 0.15rem 0.6rem; font-weight: 600; }
        .risk-band { display: inline-flex; align-items: center; gap: 0.4rem;
            font-size: 0.85rem; font-weight: 600; white-space: nowrap; }
        .band-dot { display: inline-block; width: 0.6rem; height: 0.6rem;
            border-radius: 2px; flex-shrink: 0; }
    """ + BADGE_CSS + MAP_CSS + larger + "</style>"
