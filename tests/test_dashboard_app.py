"""The dashboard must render every tab, with and without data, with no error.

Runs ``dashboard/app.py`` in Streamlit's in-process test harness against the
isolated test database. This is the check that would have caught the
Hardware Readiness tab crashing on a pandas Series whenever the engine was
running -- the two tabs after it then never rendered for a judge.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import sqlite3
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.risk_engine import compute_all
from dashboard.accessibility import PALETTES
from dashboard.formatting import database_trouble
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
    at.session_state["auto_refresh"] = False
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


def _calm_mesh(detector) -> None:
    """One good cycle in which every place is SAFE: the page would give the all-clear."""
    insert_readings(SimulatedAdapter(demo=True).read_all("normal", tick=0.0))
    insert_readings(SimulatedAdapter(demo=True).read_all("normal", tick=1.0))
    for risk in compute_all(get_latest_readings_per_node(), detector):
        insert_risk_score(risk)
    insert_alert("BRIXTON", "smog", "An old alert.", "warning", source="demo")
    record_run_start("demo", "normal", True, "demo", "calm", training_mode="synthetic")


def _only_the_way_out(at, name: str) -> None:
    """The message with what to do, and nothing that could look like an all-clear."""
    assert not at.exception, [e.message for e in at.exception]
    assert len(at.error) == 1, [e.value for e in at.error]
    assert f"delete `{name}`" in at.error[0].value and "start the engine again" in at.error[0].value
    assert not (at.tabs or at.success or at.metric or at.markdown)


def test_a_damaged_database_is_named_with_the_way_out(monkeypatch, tmp_path):
    """A power cut can leave a file that SQLite refuses; "an error" helps nobody then."""
    damaged = tmp_path / "damaged.db"
    damaged.write_bytes(b"this is no database " * 200)
    monkeypatch.setenv("CLIMATE_MESH_DB", str(damaged))
    at = _render()
    _only_the_way_out(at, "damaged.db")
    assert str(tmp_path) not in at.error[0].value  # a path can hold somebody's name


@pytest.mark.parametrize("torn", [
    "sensor_readings", "risk_scores", "alerts", "run_meta",
    "idx_readings_node", "idx_risk_node", "idx_alerts_time"])
def test_one_torn_page_ends_in_the_way_out_and_the_way_out_works(
        torn, detector, monkeypatch, tmp_path):
    """The file opens and its first page is good, as after a write that a power cut tore."""
    from data.database import close, init_db
    path = tmp_path / "torn.db"
    monkeypatch.setenv("CLIMATE_MESH_DB", str(path))
    init_db()
    _calm_mesh(detector)
    assert _render().success                      # with a good file this is an all-clear
    close()
    with contextlib.closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")   # no good copy of the page is left
        size, = db.execute("PRAGMA page_size").fetchone()
        root, = db.execute("SELECT rootpage FROM sqlite_master WHERE name=?", (torn,)).fetchone()
    with open(path, "r+b") as file:
        file.seek((root - 1) * size)
        file.write(bytes(size))
    at = _render()
    _only_the_way_out(at, "torn.db")

    path.unlink()                                 # what the message says, and the engine again
    init_db()
    _calm_mesh(detector)
    at.run()
    assert not at.exception and not at.error and len(at.tabs) == 8


@pytest.mark.parametrize("page", ["app.py", "street.py"])
def test_rows_that_a_torn_page_took_away_are_noticed(page, detector, monkeypatch, tmp_path):
    """Not every tear is an error for SQLite: here a read works, and places are just gone.

    The page is open and calm already when it happens, as on a wall for weeks.
    """
    from streamlit.testing.v1 import AppTest

    from data.database import close, get_risk_scores, init_db
    path = tmp_path / "torn.db"
    monkeypatch.setenv("CLIMATE_MESH_DB", str(path))
    init_db()
    _calm_mesh(detector)
    with contextlib.closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        size, = db.execute("PRAGMA page_size").fetchone()
    close()
    whole = path.read_bytes()
    at = AppTest.from_file(str(APP.parent / page), default_timeout=120)
    at.session_state["auto_refresh"] = False
    at.run()
    assert at.success if page == "app.py" else "Nothing to do" in at.markdown[-1].value

    def rows_left(start: int) -> int:
        """The scores that a read finds when the page there says that it holds five rows."""
        path.write_bytes(whole[:start + 3] + bytes([0, 5]) + whole[start + 5:])
        try:
            return len(get_risk_scores())
        except sqlite3.Error:
            return 0
        finally:
            close()
    leaves = [n for n in range(size, len(whole), size) if whole[n] == 13]      # pages with rows
    assert any(0 < rows_left(start) < 20 for start in leaves)      # and there it stays
    at.run()
    if page == "app.py":
        _only_the_way_out(at, "torn.db")
    else:
        assert not at.exception and "delete torn.db" in at.markdown[-1].value


READS = ["init_db", "check_database", "get_latest_readings_per_node", "get_risk_scores",
         "get_alerts", "get_latest_run_meta", "count_rows", "get_node_history", "origin_at"]


def _break(monkeypatch, read: str, problem: Exception) -> None:
    def broken(*args, **kwargs):
        raise problem
    module = "quality" if read in ("check_database", "origin_at") else "database"
    monkeypatch.setattr(f"data.{module}.{read}", broken)


@pytest.mark.parametrize("read", READS)
def test_whichever_read_fails_nothing_calm_was_said_before(read, detector, monkeypatch):
    """The page is drawn from top to bottom: a read half way down must not come after "all clear"."""
    _calm_mesh(detector)
    _break(monkeypatch, read, sqlite3.DatabaseError("database disk image is malformed"))
    _only_the_way_out(_render(), Path(os.environ["CLIMATE_MESH_DB"]).name)


def _sqlite(code: int, words: str) -> sqlite3.Error:
    """The error as SQLite raises it: with its number."""
    problem = sqlite3.OperationalError(words)
    problem.sqlite_errorcode = code
    return problem


@pytest.mark.parametrize("problem", [
    sqlite3.OperationalError("Could not decode to UTF-8 column 'level' with text '\ufffd'"),
    _sqlite(sqlite3.SQLITE_ERROR, "no such column: r.score"),
    _sqlite(sqlite3.SQLITE_ERROR, "unsupported file format"),
    _sqlite(sqlite3.SQLITE_IOERR_SHORT_READ, "disk I/O error"),
    UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")])
def test_damage_has_many_names_and_one_way_out(problem, detector, monkeypatch):
    """All of these were seen with a first page torn at random."""
    _calm_mesh(detector)
    _break(monkeypatch, "init_db", problem)
    _only_the_way_out(_render(), Path(os.environ["CLIMATE_MESH_DB"]).name)


@pytest.mark.parametrize("name", [
    "BUSY", "BUSY_SNAPSHOT", "LOCKED", "FULL", "CANTOPEN", "READONLY",
    # What a full disk gives on a read, when the engine's own files are gone; and its neighbours.
    "IOERR_SHMSIZE", "IOERR_SHMOPEN", "IOERR_SHMMAP", "IOERR_WRITE", "IOERR_FSYNC", "IOERR_LOCK"])
def test_what_passes_by_itself_costs_no_reading(name):
    heading, words = database_trouble(_sqlite(getattr(sqlite3, "SQLITE_" + name), "x"), "mesh.db")
    assert "busy" in heading and "delete" not in words


def test_the_list_of_reads_above_is_complete():
    page = APP.read_text(encoding="utf-8")
    read = set(re.findall(
        r"\b(get_\w+|init_db|check_database|count_rows|fetch_all|origin_at|_get_conn)\(", page))
    assert read == set(READS)


def test_a_busy_database_is_waited_for_and_nothing_is_deleted(detector, monkeypatch):
    _calm_mesh(detector)
    with monkeypatch.context() as patch:
        _break(patch, "get_risk_scores", _sqlite(sqlite3.SQLITE_BUSY, "database is locked"))
        at = _render(cb_safe=True)
        assert not at.exception, [e.message for e in at.exception]
        assert len(at.error) == 1 and "busy" in at.error[0].value
        assert "delete" not in at.error[0].value
        assert not (at.tabs or at.success)
    at.run()
    assert not at.error and len(at.tabs) == 8
    assert at.checkbox(key="cb_safe").value       # what the reader chose is still chosen


def _timers(monkeypatch) -> tuple[list[float], list]:
    """What the browser is told each time: after how many seconds to ask, and for what."""
    from streamlit.runtime.scriptrunner_utils.script_run_context import ScriptRunContext
    told, asks, enqueue = [], [], ScriptRunContext.enqueue

    def listen(self, message):
        if message.WhichOneof("type") == "auto_rerun":
            told.append(message.auto_rerun.interval)
            asks.append((self, message.auto_rerun.fragment_id))
        return enqueue(self, message)
    monkeypatch.setattr(ScriptRunContext, "enqueue", listen)
    return told, asks


def test_what_the_browser_asks_for_is_the_whole_page_again(detector, monkeypatch):
    """If it were less, the page would stand still, and calm, while the water rises."""
    from streamlit.runtime.scriptrunner import add_script_run_ctx
    _calm_mesh(detector)
    _, asks = _timers(monkeypatch)
    _render(auto_refresh=True)
    assert len({fragment for _, fragment in asks}) == 2      # the usual one, and one for a fault
    for context, fragment in asks:                # what Streamlit does when a timer runs out
        reruns = []
        context.script_requests = SimpleNamespace(request_rerun=reruns.append)
        try:
            add_script_run_ctx(ctx=context)
            context.fragment_storage.get(fragment)()
        finally:
            vars(threading.current_thread()).pop("streamlit_script_run_ctx", None)
        assert len(reruns) == 1 and not reruns[0].fragment_id_queue      # nothing less than all


def test_a_fault_in_the_drawing_does_not_freeze_an_all_clear(detector, monkeypatch):
    """Below "Nothing to act on" the drawing breaks off. The water may rise after that."""
    _calm_mesh(detector)
    told, _ = _timers(monkeypatch)
    with monkeypatch.context() as broken:
        def fault(*args):
            raise ValueError("a fault of our own")
        broken.setattr("sensors.daqi.band", fault)
        at = _render(auto_refresh=True)
    assert at.exception and at.success and told == [10]
    at.run()
    assert not at.exception and len(at.tabs) == 8 and told == [10, 10, 2]


@pytest.mark.parametrize("auto_refresh", [True, False])
def test_a_page_that_nobody_renews_covers_its_all_clear(auto_refresh, detector):
    """The server was started again: no timer of an open page is answered any more.

    Only the browser is left then, and all it has is what the last drawing gave it.
    """
    def cover(at):
        first = at.main[1 if auto_refresh else 0]          # only a timer may stand before it
        name, wait = re.search(r"animation: (lost-\d+) 1ms linear (\d+)s forwards", first.value).groups()
        assert f"@keyframes {name} {{ to {{ visibility: visible; }} }}" in first.value
        assert "visibility: hidden" in first.value and 10 < int(wait) <= 30
        return name, first.value

    _calm_mesh(detector)
    at = _render(auto_refresh=auto_refresh)
    assert at.success
    name, words = cover(at)
    assert ("inset: 0;" in words and "may be wrong now" in words) == auto_refresh
    assert ("Auto-refresh is switched off" in words) != auto_refresh
    at.run()
    assert cover(at)[0] != name          # the same name would let the browser count on from the first


def test_the_page_comes_back_by_itself_with_what_the_reader_chose(detector, monkeypatch):
    """A page left open on a wall: one failed read must not stop it for good.

    Every run must end (a page that reruns itself fails here on the time limit):
    only then does Streamlit take an old "all clear" off the screen.
    """
    from streamlit.testing.v1 import AppTest
    _calm_mesh(detector)
    told, _ = _timers(monkeypatch)
    monkeypatch.setattr("streamlit.elements.lib.policies._shown_default_value_warning", False)

    def talks_of_our_insides() -> bool:
        return any("Session State" in w.value for w in at.warning)
    at = AppTest.from_file(str(APP), default_timeout=30)
    at.run()
    assert at.success and told == [10, 2]         # each run of the page cancels the timers before it
    assert not talks_of_our_insides()
    at.checkbox(key="large_text").check().run()   # ticked and chosen on the page, as a reader does
    at.selectbox(key="node_detail").select("ILFORD").run()
    told.clear()
    for _ in range(2):
        with monkeypatch.context() as broken:
            _break(broken, "get_alerts", sqlite3.OperationalError("disk I/O error"))
            at.run()
        assert at.error and not (at.tabs or at.success or at.metric or at.markdown)
    assert told == [10, 2] * 2
    at.run()
    assert not at.exception and not at.error and len(at.tabs) == 8 and told == [10, 2] * 3
    assert at.checkbox(key="large_text").value and at.selectbox(key="node_detail").value == "ILFORD"
    assert not talks_of_our_insides()
    at.checkbox(key="auto_refresh").uncheck().run()
    assert len(told) == 6                         # switched off is off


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


@pytest.mark.parametrize("quality", ["stale", "missing"])
def test_hardware_panel_does_not_call_an_old_reading_a_live_one(quality):
    """A leaf that fell silent keeps its last value; the panel must not say that it is read now."""
    readings = SimulatedAdapter(demo=True).read_all("none", tick=0.0)
    readings[0] = {**readings[0], "source": "hardware", "quality_flag": quality}
    insert_readings(readings)
    at = _render()
    assert not at.exception, [e.message for e in at.exception]
    panel = at.tabs[5]
    assert not any("live reading" in s.value for s in panel.success)
    assert any("no good reading from it now" in w.value for w in panel.warning)
    text = " ".join(m.value for m in panel.markdown)
    assert "reading a physical device now" not in text
    provenance = next(m.value for m in panel.markdown if "Current node provenance" in m.value)
    assert "Physical Sensor" in provenance and quality in provenance


def test_hardware_panel_still_awaits_a_device_without_one():
    insert_readings(SimulatedAdapter(demo=True).read_all("none", tick=0.0))
    text = _hardware_panel_text()
    assert "awaiting a device" in text
    assert "reading a physical device now" not in text
