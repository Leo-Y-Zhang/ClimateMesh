"""The dashboard must answer "so what do I do?" on the screen a reader lands on.

A walkthrough of the Live Map as a non-technical first-time reader -- the kind
of person the playbooks were written for -- failed at the last step. The red
node was easy to find; the suggested actions were computed by the engine,
stored on every alert row, and displayed nowhere. These tests pin the fix: the
action, the band word and the age of the data must all be reachable without
knowing which tab to open.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path

import pytest

from backend.playbooks import PLAYBOOKS, playbook_for
from backend.risk_engine import HAZARDS, compute_all
from dashboard.formatting import (
    age_phrase, corroboration_line, headline, mark_old, measured_line, node_name,
)
from data.database import (
    _get_conn, get_latest_readings_per_node, get_risk_scores, insert_alert, insert_readings,
    insert_risk_score, record_run_start,
)
from sensors.simulated_adapter import SimulatedAdapter

APP = Path(__file__).resolve().parent.parent / "dashboard" / "app.py"
pytest.importorskip("streamlit.testing.v1")


def _seed(scenario: str, stuck: str | None = None) -> None:
    """Put one full frame of readings, scores and alerts in the database."""
    from ai.anomaly_model import AnomalyDetector
    readings = SimulatedAdapter(demo=True).read_all(scenario, tick=0.0)
    if stuck is not None:
        for reading in readings:
            if reading["node_id"] == stuck:
                reading["water_level"] = 9.0
    insert_readings(readings)
    detector = AnomalyDetector().train(quiet=True)
    from backend.risk_engine import maybe_alert
    stored = get_latest_readings_per_node()
    for risk in compute_all(stored, detector):
        insert_risk_score(risk)
        reading = next(r for r in stored if r["node_id"] == risk["node_id"])
        maybe_alert(reading, risk)
    record_run_start("demo", scenario, True, "demo", "actionability test",
                     seed=1234, commit_hash=None, training_mode="synthetic")


def _render():
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(APP), default_timeout=120)
    at.session_state["auto_refresh"] = False
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    return at


def _page(at) -> str:
    """Everything the reader can see as one searchable string."""
    parts = [m.value for m in at.markdown]
    parts += [c.value for c in at.caption]
    parts += [w.value for w in at.warning]
    parts += [e.value for e in at.error]
    parts += [s.value for s in at.success]
    parts += [h.value for h in at.subheader]
    return " ".join(str(p) for p in parts)


# --- the playbooks exist and are reachable --------------------------------

def test_every_alert_type_the_engine_can_raise_has_its_own_action():
    """Nothing the engine can alert on may fall through to the generic text."""
    generic = PLAYBOOKS["risk"]
    for alert_type in (*HAZARDS, "sensor-check"):
        steps = playbook_for(alert_type)
        assert steps, alert_type
        assert steps != generic, f"{alert_type} has no playbook of its own"


def test_dominant_hazard_is_stored_so_the_dashboard_can_pick_the_playbook(detector):
    insert_readings(SimulatedAdapter(demo=True).read_all("flood", tick=0.0))
    stored = get_latest_readings_per_node()
    results = compute_all(stored, detector)
    for risk in results:
        insert_risk_score(risk)
    by_node = {r["node_id"]: r for r in get_risk_scores()}
    assert by_node, "no risk rows were written"
    for risk in results:
        assert by_node[risk["node_id"]]["dominant_hazard"] == risk["dominant_hazard"]


# --- the reader is told what to do ----------------------------------------

def test_the_first_screen_says_what_to_do_about_the_worst_node():
    _seed("flood")
    page = _page(_render())
    assert "Act now" in page
    assert "What to do" in page
    # The actual flood playbook, verbatim, not a pointer to another tab.
    assert playbook_for("flood")[0] in page


def test_a_quiet_network_says_so_instead_of_showing_nothing():
    _seed("normal")
    page = _page(_render())
    assert "Nothing to act on" in page and "No place currently needs an alert" in page
    assert "Act now" not in page


def test_a_network_with_places_missing_is_not_called_quiet():
    """Two calm places out of twenty are no all-clear."""
    _seed("normal")
    conn = _get_conn()
    conn.execute("DELETE FROM sensor_readings WHERE node_id NOT IN ('CAMDEN', 'ILFORD')")
    conn.commit()
    at = _render()
    page = _page(at)
    assert "Nothing to act on" not in page
    assert any("No node with a good reading is at" in i.value for i in at.info)
    assert "2/20 nodes" in page
    # Neither the sentence that is read out nor the warning at the top forgets the other 18.
    assert "Nothing needs action" not in page and "20 places are being watched" in page
    assert "No good reading now from Thames Barrier" in page and "15 more places" in page
    assert "No place currently needs an alert" not in page      # the preview of a message


def test_an_uncorroborated_node_sends_the_reader_to_the_sensor_not_the_river():
    """One stuck water sensor must read as equipment to check, not a flood."""
    _seed("normal", stuck="REGENTS-CANAL")
    page = _page(_render())
    assert "No neighbour sees this" in page
    assert playbook_for("sensor-check")[0] in page
    # It must not tell anyone to run a flood evacuation on one broken sensor.
    assert playbook_for("flood")[2] not in page


# --- severity is legible without relying on colour ------------------------

def test_the_band_word_appears_beside_every_score_in_the_sidebar():
    _seed("flood")
    at = _render()
    nodes = at.sidebar.dataframe[0].value
    assert len(nodes) == 20, "the sidebar node table did not render"
    assert nodes["Score"].notna().all()
    assert set(nodes["Band"]) <= {"SAFE", "MODERATE", "WARNING", "CRITICAL"}


def test_the_header_names_the_highest_risk_node_and_its_band():
    """The top of the page must answer "how bad is it, and where?"."""
    _seed("flood")
    at = _render()
    worst = next(m.value for m in at.markdown if "Act now: " in m.value)
    assert "100/100" in worst and "CRITICAL" in worst
    assert "Digital Twin (Demo)" in worst          # the message carries its own source
    # It must name a node that really is at the top score. Four nodes tie at
    # 100/100 in the flood frame, so pinning one of them would pin a tie-break,
    # not the behaviour; what matters is that the message and the ring on the
    # map never name different nodes (see test_audit_regressions.py).
    top_score = max(r["score"] for r in get_risk_scores())
    named = {node_name(r["node_id"]) for r in get_risk_scores()
             if r["score"] == top_score}
    assert any(f"flood risk at {escape(name)}</p>" in worst for name in named), (worst, named)


def test_node_detail_opens_at_the_worst_place_and_then_stays_where_it_was_put():
    _seed("flood")
    at = _render()
    box = next(s for s in at.selectbox if s.label == "Select node")
    assert box.value == "REGENTS-CANAL"
    at = box.set_value("ILFORD").run()
    at = at.run()
    assert next(s for s in at.selectbox if s.label == "Select node").value == "ILFORD"


def test_the_first_line_says_that_nothing_was_measured():
    _seed("flood")
    at = _render()
    first = next(m.value for m in at.markdown if "lost-page" not in m.value)      # that one is hidden
    assert first.startswith(
        "**All 20 readings are simulated. None of them was measured.**")


@pytest.mark.parametrize("sources, line", [
    ([], "No readings yet."),
    (["demo"] * 3, "All 3 readings are simulated. None of them was measured."),
    (["hardware"] + ["simulation"] * 19, "20 readings: 1 from a physical sensor, 19 simulated."),
    (["api"] * 20, "20 readings: 20 from the live weather feed."),
    (["hardware", "api", "archive", "demo", "typo"],
     "5 readings: 1 from a physical sensor, 1 from the live weather feed, 1 recorded, "
     "1 simulated, 1 of unknown origin."),
])
def test_measured_line_counts_the_rows_and_never_rounds_up(sources, line):
    assert measured_line([{"source": s} for s in sources]) == line


@pytest.mark.parametrize("quality, words", [("stale", "old data"), ("missing", "no good reading")])
def test_a_sensor_that_went_quiet_is_not_counted_as_measuring(quality, words):
    """The line says what is measured now; the value a silent sensor left behind is not."""
    quiet = {"source": "hardware", "quality_flag": quality}
    others = [{"source": "simulation", "quality_flag": "ok"}] * 18
    assert measured_line([quiet, *others]) == (
        f"19 readings: 1 from a physical sensor ({words}), 18 simulated.")
    assert measured_line([quiet, {"source": "hardware", "quality_flag": "estimated"}, *others]) == (
        f"20 readings: 1 from a physical sensor, 1 from a physical sensor ({words}), "
        "18 simulated.")
    assert measured_line([{"source": "api", "quality_flag": quality}] * 20) == (
        f"20 readings: 20 from the live weather feed ({words}).")


@pytest.mark.parametrize("scored", [0, 1, 19])
def test_places_without_a_score_yet_are_no_all_clear(scored):
    """The engine writes the scores one by one: for a moment some places have none."""
    _seed("normal")
    conn = _get_conn()
    conn.execute("DELETE FROM alerts")
    conn.execute("DELETE FROM risk_scores WHERE node_id NOT IN "
                 "(SELECT node_id FROM risk_scores ORDER BY node_id LIMIT ?)", (scored,))
    conn.commit()
    at = _render()
    page = _page(at)
    assert not at.success and "Nothing to act on" not in page and "Nothing needs action" not in page
    assert "within safe parameters" not in page and "within learned baseline" not in page
    assert "nan" not in re.sub(r"<style.*?</style>", "", page, flags=re.S).lower().split()


def _age(table: str, minutes: int, where: str = "1") -> None:
    then = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()
    conn = _get_conn()
    conn.execute(f"UPDATE {table} SET timestamp=? WHERE {where}", (then,))
    conn.commit()


@pytest.mark.parametrize("table", ["sensor_readings", "risk_scores"])
def test_a_place_that_nobody_renews_is_not_calm_among_fresh_ones(table):
    """Its last row says "ok" for ever; only its time tells that nothing came after it."""
    _seed("normal")
    _age(table, 10, "node_id = 'REGENTS-CANAL'")
    at = _render()
    page = _page(at)
    assert not at.success and "Nothing needs action" not in page
    assert "19/20 nodes with a good reading" in page
    assert "No good reading now from Regent's Canal" in page
    nodes = at.sidebar.dataframe[0].value.set_index("Node")["Band"]
    assert nodes["Regent's Canal"] == "NO READING" and (nodes == "SAFE").sum() == 19


@pytest.mark.parametrize("table", ["sensor_readings", "risk_scores"])
def test_an_engine_that_stopped_leaves_no_all_clear_behind(table):
    _seed("normal")
    assert len(_render().success) == 3            # the same page, while the engine runs
    _age(table, 3)
    at = _render()
    page = _page(at)
    assert not at.success and "Nothing needs action" not in page
    assert "No place currently needs an alert" not in page
    assert "0/20 nodes with a good reading" in page
    assert set(at.sidebar.dataframe[0].value["Band"]) == {"NO READING"}


def test_a_high_place_that_nobody_renews_keeps_its_level():
    _seed("flood")
    _age("sensor_readings", 10)
    act_now = next(m.value for m in _render().markdown if "Act now: " in m.value)
    assert "CRITICAL (old data)" in act_now and "stale" in act_now


@pytest.mark.parametrize("seconds, flag, now", [
    (0, "ok", "ok"), (110, "ok", "ok"), (130, "ok", "stale"), (130, "estimated", "stale"),
    (130, "missing", "missing"), (110, "stale", "stale"),
    (-600, "ok", "stale"),                        # the clock was set back: its age is unknown
    (None, "ok", "stale")])
def test_a_reading_is_old_after_two_minutes_whatever_it_says(seconds, flag, now):
    when = ("no time" if seconds is None else
            (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat())
    row = {"node_id": "CAMDEN", "quality_flag": flag, "timestamp": when}
    fresh = dict(row, timestamp=datetime.now(timezone.utc).isoformat())
    assert [r["quality_flag"] for r in mark_old([row], [])] == [now]
    assert [r["quality_flag"] for r in mark_old([fresh], [row])] == [now]      # its score
    assert row["quality_flag"] == flag            # the row that came in is not changed


def test_every_alert_type_has_its_own_headline():
    lines = {kind: headline(kind, "Camden") for kind in PLAYBOOKS}
    assert len(set(lines.values())) == len(lines)
    assert all(line.endswith("at Camden") for line in lines.values())
    assert headline("sensor-check", "Camden") == "check the sensor at Camden"
    assert headline(None, "Camden") == "high risk at Camden"


# --- the reader can tell how old the data is ------------------------------

def test_fresh_readings_are_timestamped_on_the_page():
    _seed("flood")
    page = _page(_render())
    assert "readings updated" in page


def test_stale_readings_are_flagged_rather_than_shown_as_current():
    _seed("flood")
    from data.database import _get_conn
    old = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()
    conn = _get_conn()
    conn.execute("UPDATE sensor_readings SET timestamp=?", (old,))
    conn.commit()
    page = _page(_render())
    assert "older than two minutes" in page


@pytest.mark.parametrize("seconds,expected", [
    (0, "0 s ago"), (4.4, "4 s ago"), (89, "89 s ago"),
    (90, "2 min ago"), (600, "10 min ago"),
    (5400, "1 h 30 min ago"), (7500, "2 h 05 min ago"),
    (-3, "0 s ago"),          # a clock skewed the wrong way must not read "-3 s"
])
def test_age_phrase_reads_like_a_human_wrote_it(seconds, expected):
    assert age_phrase(seconds) == expected


def test_node_names_match_the_map_labels():
    assert node_name("REGENTS-CANAL") == "Regent's Canal"
    assert node_name("NOT-A-NODE") == "NOT-A-NODE"


def test_corroboration_line_is_silent_for_a_node_nobody_needs_to_look_at():
    assert corroboration_line("quiet", 0, 4) == ""
    assert "check the equipment" in corroboration_line("uncorroborated", 0, 4)
    assert "Confirmed by the mesh" in corroboration_line("corroborated", 3, 4)


def test_alerts_carry_their_playbook_into_the_overview():
    _seed("flood")
    insert_alert("BRIXTON", "smog", "Air quality falling near Brixton.", "warning",
                 scenario="flood", playbook="(1) Reduce outdoor activity", source="demo")
    page = _page(_render())
    assert playbook_for("smog")[0] in page
