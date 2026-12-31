"""The dashboard must render every tab, with and without data, with no error.

Runs ``dashboard/app.py`` in Streamlit's in-process test harness against the
isolated test database. This is the check that would have caught the
Hardware Readiness tab crashing on a pandas Series whenever the engine was
running -- the two tabs after it then never rendered for a judge.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.risk_engine import compute_all
from dashboard.accessibility import PALETTES
from data.database import (
    get_latest_readings_per_node, insert_alert, insert_readings, insert_risk_score,
    record_run_start,
)
from sensors.simulated_adapter import SimulatedAdapter

APP = Path(__file__).resolve().parent.parent / "dashboard" / "app.py"
pytest.importorskip("streamlit.testing.v1")


def _render(**state):
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(APP), default_timeout=120)
    at.session_state["auto_refresh"] = False  # otherwise the page reruns forever
    for key, value in state.items():
        at.session_state[key] = value
    at.run()
    return at


def test_dashboard_renders_with_an_empty_database():
    at = _render()
    assert not at.exception, [e.message for e in at.exception]
    assert [tab.label for tab in at.tabs] == [
        "Live Map", "Network Overview", "Node Detail", "AI Explainability",
        "Evidence & Validation", "Hardware Readiness", "Project Summary", "Real events",
    ]
    assert any("No data yet" in w.value for w in at.warning)


def test_dashboard_renders_every_tab_with_live_data(detector, tmp_path, monkeypatch):
    readings = SimulatedAdapter(demo=True).read_all("heatwave", tick=0.0)
    insert_readings(readings)
    insert_readings(SimulatedAdapter(demo=True).read_all("heatwave", tick=1.0))
    results = compute_all(get_latest_readings_per_node(), detector)
    for risk in results:
        insert_risk_score(risk)
    insert_alert("BRIXTON", "heatwave", "Heat risk rising near Brixton.", "critical",
                 scenario="heatwave", playbook="(1) Open cooling spaces", source="demo")
    record_run_start("demo", "heatwave", True, "demo", "dashboard test",
                     seed=1234, commit_hash=None, training_mode="synthetic")

    at = _render()
    assert not at.exception, [e.message for e in at.exception]
    assert len(at.tabs) == 8
    page = " ".join(m.value for m in at.markdown)
    assert "Why:" in page                       # Node Detail rendered
    assert "Current node provenance" in page    # Hardware Readiness rendered
    subheaders = " ".join(h.value for h in at.subheader).lower()
    assert "project summary" in subheaders       # Project Summary rendered
    assert "low temperature" not in page
    labels = {m.label for m in at.metric}
    assert {"Average risk", "Total readings"} <= labels
    assert any("demo mode" in c.value and "20/20 nodes" in c.value for c in at.caption)
    # Air quality reads as the UK index with Defra's band word and health advice.
    assert {"Air quality (UK index)", "Avg temp / highest air quality index"} <= labels
    assert any(" of 10 (" in str(m.value) for m in at.metric if m.label == "Air quality (UK index)")
    captions = " ".join(c.value for c in at.caption)
    assert "UK Daily Air Quality Index" in captions and "Health advice:" in captions
    assert "AQI" not in " ".join(str(m.label) for m in at.metric)
    nodes = at.sidebar.dataframe[0].value
    assert list(nodes.columns) == ["Node", "Score", "Band", "Source"]
    assert nodes["Score"].is_monotonic_decreasing
    assert set(nodes["Source"]) == {"Twin"}  # short label; full wording is in the header badges
    checks = at.tabs[5].dataframe[0].value
    assert list(checks.columns) == ["Check", "Result"]
    assert set(checks["Result"][:2]) <= {"Yes", "No"}
    assert list(checks["Result"][2:]) == ["Not chosen yet"]  # the air-quality sensor
    figures = [json.loads(chart.proto.spec) for chart in at.get("plotly_chart")]
    assert all(fig["layout"]["template"]["layout"]["colorway"] == ["#2b5a7a"]
               for fig in figures)
    history = [json.loads(chart.proto.spec) for chart in at.tabs[2].get("plotly_chart")
               if any(trace.get("mode") == "lines" for trace in json.loads(chart.proto.spec)["data"])]
    assert [fig["layout"]["title"]["text"] for fig in history] == [
        "Temperature (°C)", "Water level (m)", "Air quality (UK DAQI 1-10)", "Barometric pressure (hPa)",
    ]


def test_recent_alerts_are_limited_and_playbooks_grouped(detector):
    insert_readings(SimulatedAdapter(demo=True).read_all("flood", tick=0.0))
    for risk in compute_all(get_latest_readings_per_node(), detector):
        insert_risk_score(risk)
    for i in range(15):
        insert_alert("BRIXTON", "flood" if i % 2 else "sensor-check",
                     f"Test alert {i}", "warning", source="demo")
    at = _render()
    assert not at.exception, [e.message for e in at.exception]
    overview = at.tabs[1]
    table = overview.dataframe[0].value
    assert list(table.columns) == ["Time", "Node", "Severity", "Type", "Source", "Data",
                                   "Message"]
    assert len(table) == 12
    assert {e.label for e in overview.expander} == {
        "What to do about this flood alert", "What to do about this sensor-check alert",
    }
    assert len(overview.expander) == 2


def test_a_damaged_database_is_named_with_the_way_out(monkeypatch, tmp_path):
    """A power cut can leave a file that SQLite refuses; "an error" helps nobody then."""
    damaged = tmp_path / "damaged.db"
    damaged.write_bytes(b"this is no database " * 200)
    monkeypatch.setenv("CLIMATE_MESH_DB", str(damaged))
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(APP), default_timeout=120).run()
    assert not at.exception, [e.message for e in at.exception]
    assert len(at.error) == 1 and "delete `damaged.db`" in at.error[0].value
    assert str(tmp_path) not in at.error[0].value  # a path can hold somebody's name
    assert not at.tabs and not at.success          # and nothing that could look like an all-clear


def test_dashboard_renders_with_accessibility_and_data(detector):
    insert_readings(SimulatedAdapter(demo=True).read_all("flood", tick=0.0))
    for risk in compute_all(get_latest_readings_per_node(), detector):
        insert_risk_score(risk)

    at = _render(cb_safe=True, large_text=True)
    assert not at.exception, [e.message for e in at.exception]
    assert at.checkbox(key="cb_safe").value
    assert at.checkbox(key="large_text").value
    assert any("font-size: 120%" in m.value for m in at.markdown)
    assert any(e.label == "Text-message alert (preview)" for e in at.expander)
    assert any("Nothing is sent" in c.value for c in at.caption)
    assert any("characters out of 160" in c.value for c in at.caption)
    assert any("Climate Mesh:" in c.value for c in at.code)

    palette = PALETTES["colour-blind safe"]
    figures = [json.loads(chart.proto.spec) for chart in at.get("plotly_chart")]
    live_map = next(m.value for m in at.tabs[0].markdown if "mesh-map" in m.value)
    assert f"fill:{palette['CRITICAL']}" in live_map
    assert PALETTES["standard"]["CRITICAL"] not in live_map
    # Node Detail also has bars for sensor factors, which are not risk bands.
    risk_chart = next(fig for fig in figures if fig["layout"].get("xaxis", {}).get(
        "title", {}).get("text") == "Risk score (0–100)")
    bars = [t for t in risk_chart["data"] if t["type"] == "bar"]
    assert bars
    assert all(t["marker"]["color"] == palette[t["name"]] for t in bars)
    assert not any(t["type"] == "pie" for fig in figures for t in fig["data"])
    band_counts = [m.value for m in at.tabs[1].markdown if 'class="risk-band"' in m.value]
    assert len(band_counts) == 5          # the four levels and NO READING
    for band, colour in palette.items():
        assert any(band in label and f"background:{colour}" in label for label in band_counts)


def test_real_events_work_without_live_data():
    at = _render()
    assert at.tabs[-1].label == "Real events"
    assert any("Recorded (archive)" in m.value for m in at.markdown)
    next(s for s in at.selectbox if s.label == "Recorded event").select("heat-2022-07-19").run()
    assert not at.exception, [e.message for e in at.exception]
    at.slider[0].set_value(14).run()
    assert not at.exception, [e.message for e in at.exception]
    assert any("2022-07-18T14:00" in m.value for m in at.markdown)


def test_real_events_missing_outputs_show_generation_command(monkeypatch, tmp_path):
    from dashboard import real_events
    monkeypatch.setattr(real_events, "ROOT", tmp_path)
    at = _render()
    assert not at.exception, [e.message for e in at.exception]
    assert any("python scripts/replay_event.py --all" in c.value for c in at.code)


def _hardware_panel_text() -> str:
    at = _render()
    assert not at.exception, [e.message for e in at.exception]
    return " ".join(m.value for m in at.tabs[5].markdown)


def test_hardware_panel_says_a_device_is_being_read_when_one_is():
    # Seen on the real Pi 5: with the GDX-WTHR live, the panel still said
    # "awaiting a device" under its own "a physical device has actually
    # opened" banner.
    readings = SimulatedAdapter(demo=True).read_all("none", tick=0.0)
    readings[0] = {**readings[0], "source": "hardware", "quality_flag": "estimated"}
    insert_readings(readings)
    text = _hardware_panel_text()
    assert "awaiting a device" not in text
    assert "reading a physical device now" in text
    assert "./setup_pi.sh --hardware" in text


def test_hardware_panel_still_awaits_a_device_without_one():
    insert_readings(SimulatedAdapter(demo=True).read_all("none", tick=0.0))
    text = _hardware_panel_text()
    assert "awaiting a device" in text
    assert "reading a physical device now" not in text
