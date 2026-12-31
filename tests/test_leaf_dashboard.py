"""The leaf node on the dashboard's Hardware Readiness tab.

The engine writes data/leaf_status.json after every poll; the dashboard only
reads it. ``dashboard/leaf_panel.py`` turns it into the words and the table,
so the wording is tested directly, then two page renders check the tab.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from dashboard.leaf_panel import leaf_panel, read_status
from data.database import insert_readings
from sensors import leaf_adapter
from sensors.simulated_adapter import SimulatedAdapter
from tests.leaf_fakes import leaf_payload

APP = Path(__file__).resolve().parent.parent / "dashboard" / "app.py"
NOW = datetime(2026, 12, 16, 9, 0, 0, tzinfo=timezone.utc)


def status(state="live", reading_age=4.0, written_age=1.0, **changes):
    payload = leaf_payload(depth=7.2, tips=14, day="2026-12-16")
    result = {
        "written_utc": (NOW - timedelta(seconds=written_age)).isoformat(),
        "address": "192.168.1.50", "node_id": "REGENTS-CANAL", "state": state,
        "last_error": None if state == "live" else "no complete answer within 2 s",
        "last_reading_utc": (NOW - timedelta(seconds=reading_age)).isoformat(),
        "fresh_seconds": 15.0, "stale_seconds": 60.0, "dry_depth_cm": 0.5,
        "flood_depth_cm": 10.0, "water_level_m": 3.284, "water_from": "depth",
        "reading": payload,
    }
    result.update(changes)
    return result


def _rows(panel):
    return {row["Item"]: row["Value"] for row in panel["rows"]}


def test_no_status_explains_how_to_add_a_leaf():
    panel = leaf_panel(None, NOW)
    assert panel["tone"] == "info" and panel["rows"] == []
    assert "data/sensor_config.json" in panel["headline"]
    assert "docs/leaf_node.md" in panel["headline"]


def test_a_live_leaf_shows_its_address_age_tips_depth_and_health():
    panel = leaf_panel(status(), NOW)
    assert panel["tone"] == "success"
    assert "live" in panel["headline"] and "4 s ago" in panel["headline"]
    rows = _rows(panel)
    assert rows["Address"] == "192.168.1.50"
    assert rows["Stands in for"] == "Regent's Canal (Little Venice), node REGENTS-CANAL"
    assert rows["Last reading"] == "4 s ago"
    assert rows["Water depth"] == "7.2 cm (this site floods at 10.0 cm)"
    assert rows["Rain gauge"].startswith("14 tips: 3.91 mm today")
    assert rows["Water level used"] == "3.28 m, from the depth"
    assert "distance ok (5 of 5 pings)" in rows["Health"]
    assert "Wi-Fi -60 dBm" in rows["Health"]


@pytest.mark.parametrize("state, tone, words", [
    ("stale", "warning", "flagged stale"),
    ("fallback", "warning", "flagged missing"),
    ("waiting", "info", "Waiting for the leaf node"),
])
def test_a_quiet_leaf_says_what_its_node_is_doing(state, tone, words):
    panel = leaf_panel(status(state, reading_age=30.0), NOW)
    assert panel["tone"] == tone
    assert words in panel["headline"]
    assert "no complete answer within 2 s" in panel["headline"]


def test_an_old_status_means_the_engine_is_not_polling():
    panel = leaf_panel(status(written_age=600.0, reading_age=601.0), NOW)
    assert panel["tone"] == "warning"
    assert "has not polled the leaf node for 10 min" in panel["headline"]


def test_health_problems_are_spelled_out():
    reading = leaf_payload(depth=0.0, day="boot+0", distance_cm=None, depth_cm=None)
    reading["health"].update(distance="no_signal", pings_valid=0, rain_switch="stuck_closed",
                             clock="unset", wifi_rssi=None)
    rows = _rows(leaf_panel(status(reading=reading, water_from="rain"), NOW))
    assert rows["Water depth"].startswith("no depth")
    assert "check its four wires" in rows["Health"]
    assert "rain wires may be touching" in rows["Health"]
    assert "clock not set" in rows["Health"]
    assert "since the leaf started" in rows["Rain gauge"]


@pytest.mark.parametrize("damage", [
    {"reading": {"depth_cm": 3.0}},                   # a reading missing most fields
    {"flood_depth_cm": "deep"},
    {"water_level_m": "high"},
    {"last_reading_utc": 12345, "state": None},
])
def test_a_damaged_status_never_breaks_the_tab(damage):
    panel = leaf_panel(status(**damage), NOW)
    assert panel["tone"] in ("success", "info", "warning")
    assert isinstance(panel["headline"], str) and panel["headline"]
    damage = {**damage, "flood_depth_cm": 10 ** 400}      # a number that no float can hold
    assert "could not be read" in leaf_panel(status(**damage), NOW)["headline"]


@pytest.mark.parametrize("raw", ["{not json", "[]", "null", "5"])
def test_an_unreadable_status_file_is_no_status(tmp_path, raw):
    path = tmp_path / "leaf_status.json"
    path.write_text(raw)
    assert read_status(path) == {}
    assert "could not be read" in leaf_panel(read_status(path), NOW)["headline"]
    assert read_status(tmp_path / "absent.json") is None
    path.write_text(json.dumps(status()))
    assert read_status(path) == status()
    # What the page itself uses, outside the panel: a place on the map, and text to print.
    for damage in ({"node_id": []}, {"node_id": {}}, {"node_id": None}, {"address": 10 ** 400}, {"address": [1, 2]},
                   {"address": "\ud800"}, {"last_error": "\ud800"}, {"reading": {"board": "\ud800"}}):
        path.write_text(json.dumps(status(**damage)))
        assert read_status(path) == {}, damage


# --- The page itself -----------------------------------------------------------

def _render(at_tab=5):
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(APP), default_timeout=120)
    at.session_state["auto_refresh"] = False
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    return at


@pytest.fixture
def live_leaf(tmp_path, monkeypatch):
    path = tmp_path / "leaf_status.json"
    live = status()
    now = datetime.now(timezone.utc)
    live["written_utc"] = now.isoformat()
    live["last_reading_utc"] = (now - timedelta(seconds=3)).isoformat()
    path.write_text(json.dumps(live))
    monkeypatch.setattr(leaf_adapter, "STATUS_PATH", path)
    readings = SimulatedAdapter(demo=True).read_all("none", tick=0.0)
    readings = [dict(r, source="hardware", is_simulated=False, quality_flag="estimated",
                     scenario="observed") if r["node_id"] == "REGENTS-CANAL" else r
                for r in readings]
    insert_readings(readings)


def test_the_hardware_tab_shows_the_live_leaf(live_leaf):
    pytest.importorskip("streamlit.testing.v1")
    at = _render()
    tab = at.tabs[5]
    text = " ".join(m.value for m in tab.markdown)
    assert "Leaf node (Pico 2 W)" in text
    assert any("Leaf node live" in s.value for s in tab.success)
    leaf_rows = tab.dataframe[1].value
    assert list(leaf_rows.columns) == ["Item", "Value"]
    values = dict(zip(leaf_rows["Item"], leaf_rows["Value"]))
    assert values["Address"] == "192.168.1.50"
    assert values["Water depth"].startswith("7.2 cm")
    # Only the leaf's node is hardware, so the Vernier path is still waiting.
    assert "Vernier adapter pathway (implemented, awaiting a device)" in text
    # The checks table says what is true of air quality: no sensor is chosen yet.
    checks = dict(zip(*(tab.dataframe[0].value[c] for c in ("Check", "Result"))))
    assert list(checks) == ["Looks like a Raspberry Pi", "Vernier weather library",
                            "Air-quality sensor"]
    assert checks["Air-quality sensor"] == "Not chosen yet"
    assert "ADC" not in APP.read_text(encoding="utf-8")


def test_node_detail_says_what_the_leaf_measures(live_leaf):
    pytest.importorskip("streamlit.testing.v1")
    at = _render()
    next(s for s in at.selectbox if s.label == "Select node").select("REGENTS-CANAL").run()
    assert not at.exception, [e.message for e in at.exception]
    captions = " ".join(c.value for c in at.tabs[2].caption)
    assert "Pico 2 W leaf node" in captions
    assert "placeholders on this device" not in captions
