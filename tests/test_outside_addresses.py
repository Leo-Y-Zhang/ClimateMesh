"""Nobody outside learns that somebody has the dashboard open.

The page is made by Streamlit, which reports its use to its makers unless it is
told not to, so the option is read back the way Streamlit reads it. What we draw
ourselves is searched for anything a browser would fetch from another address.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from backend.risk_engine import compute_all
from data.database import get_latest_readings_per_node, insert_readings, insert_risk_score
from sensors.simulated_adapter import SimulatedAdapter

ROOT = Path(__file__).resolve().parent.parent
pytest.importorskip("streamlit.testing.v1")

# What makes a browser ask another address by itself. A link that somebody clicks does not.
FETCHES = re.compile(
    r"""(?:src|srcset|poster|data|background)\s*=\s*["']?\s*(?:https?:)?//"""
    r"""|url\(\s*["']?\s*(?:https?:)?//|@import|<link\b|!\[[^\]]*\]\(\s*(?:https?:)?//"""
    r"""|\bfetch\s*\(|XMLHttpRequest|sendBeacon|EventSource|WebSocket|\bimport\s*\(""", re.I)
# Plotly fetches coast lines, streets and tiles for these.
OUTSIDE_PLOTS = {"geo", "mapbox", "map"}


def test_streamlit_is_told_to_report_nothing(monkeypatch):
    """The browser gets this option with its first message, and sends or stays silent by it."""
    from streamlit import config
    monkeypatch.delenv("STREAMLIT_BROWSER_GATHER_USAGE_STATS", raising=False)
    monkeypatch.chdir(ROOT)                       # where every start command runs
    config.get_config_options(force_reparse=True)
    assert config.get_option("browser.gatherUsageStats") is False
    # Without an address of its own, a headless Streamlit asks an outside service for ours.
    assert config.is_manually_set("server.address")
    assert config.get_option("server.address") == "127.0.0.1"


def _drawn(page: str) -> tuple[str, list[dict]]:
    """Everything the page puts into the browser as HTML or CSS, and its charts."""
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT / "dashboard" / page), default_timeout=120)
    at.session_state["auto_refresh"] = False
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    assert not at.get("deck_gl_json_chart")       # st.map and pydeck fetch street tiles
    assert all(i.url.startswith("/") for found in at.get("imgs") for i in found.proto.imgs)
    html = [m.value for m in at.markdown] + [c.value for c in at.caption]
    html += [frame.proto.srcdoc or frame.proto.src for frame in at.get("iframe")]
    return "\n".join(html), [json.loads(c.proto.spec) for c in at.get("plotly_chart")]


@pytest.mark.parametrize("page", ["app.py", "street.py"])
def test_the_page_fetches_nothing_from_another_address(page, detector):
    insert_readings(SimulatedAdapter(demo=True).read_all("flood", tick=0.0))
    for risk in compute_all(get_latest_readings_per_node(), detector):
        insert_risk_score(risk)
    html, charts = _drawn(page)
    assert "<style>" in html and ("speechSynthesis" in html or page == "street.py")
    assert [m.group(0) for m in FETCHES.finditer(html)] == []
    for chart in charts:
        kinds = {trace.get("type") for trace in chart["data"]}
        assert not [k for k in kinds if re.search("geo|map", str(k)) and k != "heatmap"]
        assert not OUTSIDE_PLOTS & set(chart["layout"]) and "images" not in chart["layout"]


def test_no_icon_comes_from_an_icon_service():
    """An emoji or a ":material/" icon as the picture of the browser tab is fetched from outside."""
    for page in (ROOT / "dashboard").glob("*.py"):
        assert not re.search(r"page_icon|:material/", page.read_text(encoding="utf-8")), page.name


@pytest.mark.parametrize("asks", [
    '<img src="https://tiles.example/1.png">', "<img src=//tiles.example/1.png>",
    "background: url(https://a.example/x.png)", "@import 'a.css'", "![x](https://a.example/x.png)",
    '<link rel="stylesheet" href="https://fonts.example/css">', "fetch('https://a.example')",
])
def test_the_search_finds_what_would_ask_outside(asks):
    assert FETCHES.search(asks)
    assert not FETCHES.search('<a href="https://www.gov.uk/">gov.uk</a> an important place')
