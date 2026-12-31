"""Every place that shows a level says so when the data behind it is old or missing.

Each page below is drawn from a real engine cycle in which one node has no good
reading, once with a calm score and once with a high one.
"""
import csv
import json
import re
from pathlib import Path

import pytest

import run
from dashboard.accessibility import sms_alert, spoken_summary
from data.database import get_latest_readings_per_node, get_risk_scores
from scripts import export_evidence
from sensors.simulated_adapter import SimulatedAdapter

APP = Path(__file__).parent.parent / "dashboard" / "app.py"
NODE = "REGENTS-CANAL"


class Mesh(SimulatedAdapter):
    """The demo mesh with one node whose sensor gives no good reading."""

    def __init__(self, quality, water):
        super().__init__(demo=True)
        self.lost = {"quality_flag": quality, "water_level": water}

    def read_all(self, scenario="normal", tick=0.0):
        return [dict(r, **self.lost) if r["node_id"] == NODE else r
                for r in super().read_all(scenario, tick)]


def page(detector, quality, water):
    """The dashboard after one cycle, with the lost node chosen in Node Detail."""
    from streamlit.testing.v1 import AppTest
    run.run_once(Mesh(quality, water), detector, "normal", 0.0)
    at = AppTest.from_file(str(APP), default_timeout=120)
    at.session_state["auto_refresh"] = False
    at.run()
    at = next(s for s in at.selectbox if s.label == "Select node").set_value(NODE).run()
    assert not at.exception
    return at


def words(at, *kinds):
    return "\n".join(re.sub(r"<[^>]*>", "", str(e.value)) for k in kinds for e in getattr(at, k))


def table(at, column):
    return next(d.value for d in at.dataframe if column in d.value.columns)


def traces(at):
    return [t for chart in at.get("plotly_chart")
            for t in json.loads(chart.proto.spec or "{}").get("data", [])]


@pytest.mark.parametrize("quality, mark", [("stale", " (old)"), ("missing", " (estimate)")])
def test_a_calm_score_without_a_reading_is_nowhere_called_safe(detector, quality, mark):
    at = page(detector, quality, 1.0)
    text = words(at, "markdown", "caption", "success", "info", "warning")
    assert "conditions normal" not in text and "we cannot say that it is safe" in text
    metrics = {m.label: m.value for m in at.metric}
    assert (metrics["SAFE nodes"], metrics["NO READING nodes"]) == ("19", "1")
    assert "Risk score" + mark in metrics and "Water level" + mark in metrics
    row = table(at, "Band")
    assert list(row[row["Node"].str.contains("Regent")]["Band"]) == ["NO READING"]
    assert "within learned baseline" not in text and "within safe parameters" not in text


def test_the_map_and_the_bars_mark_a_place_without_a_reading(detector):
    at = page(detector, "missing", 1.0)
    drawn = traces(at)
    live_map = next(m.value for m in at.tabs[0].markdown if "mesh-map" in m.value)
    card = next(c for c in live_map.split('<g class="tip">')[1:] if "Regent" in c)
    assert "NO READING" in card and "data: missing" in card and "SAFE" not in card
    assert "no good reading now" in live_map
    assert any(t.get("name") == "NO READING" for t in drawn)      # its own colour in the bars


@pytest.mark.parametrize("quality, mark", [("stale", "old data"), ("missing", "no good reading")])
def test_a_high_score_without_a_reading_keeps_its_level_and_says_so(detector, quality, mark):
    at = page(detector, quality, 8.0)
    shown = f"WARNING ({mark})"
    text = words(at, "markdown")
    assert text.count(shown) >= 2                                 # Act now, and Node Detail
    assert f"This is worked out with {mark}" in text
    row = table(at, "Band")
    assert list(row[row["Node"].str.contains("Regent")]["Band"]) == [shown]
    metrics = {m.label: m.value for m in at.metric}
    assert (metrics["WARNING nodes"], metrics["NO READING nodes"]) == ("1", "0")
    assert any("Act now" in m.value and shown in m.value for m in at.tabs[0].markdown)
    alert = table(at, "Message").iloc[0]
    assert (alert["Source"], alert["Data"]) == ("Twin", quality)


def test_good_readings_are_shown_as_before(detector):
    at = page(detector, "ok", 1.0)
    metrics = {m.label: m.value for m in at.metric}
    assert (metrics["SAFE nodes"], metrics["NO READING nodes"]) == ("20", "0")
    assert "Risk score" in metrics and "conditions normal" in words(at, "markdown")
    assert not any("no good reading now" in m.value for m in at.tabs[0].markdown)


def test_the_spoken_text_and_the_text_message_say_that_the_data_is_old(detector):
    run.run_once(Mesh("stale", 8.0), detector, "normal", 0.0)
    quality = {r["node_id"]: r["quality_flag"] for r in get_latest_readings_per_node()}
    row = next(dict(r, quality_flag=quality[NODE]) for r in get_risk_scores()
               if r["node_id"] == NODE)
    assert "There is old data there." in spoken_summary([row])
    message = sms_alert(row)
    assert "old data" in message and len(message) <= 160


def test_the_export_keeps_the_quality_next_to_every_score_and_alert(
        detector, tmp_path, monkeypatch):
    summary = run.run_once(Mesh("missing", 8.0), detector, "normal", 0.0)
    assert summary["no_good_reading"] == 1
    monkeypatch.setattr(export_evidence, "OUT_DIR", tmp_path)
    export_evidence.main()
    for name in ("risk_scores.csv", "alerts.csv"):
        with open(tmp_path / name, encoding="utf-8", newline="") as file:
            rows = {r["node_id"]: r for r in csv.DictReader(file)}
        assert (rows[NODE]["source"], rows[NODE]["quality_flag"]) == ("demo", "missing")
    latest = json.loads((tmp_path / "run_summary.json").read_text(encoding="utf-8"))["latest"]
    assert latest["nodes_without_a_good_reading"] == [NODE]
    assert (latest["highest_risk_node"], latest["highest_risk_quality"]) == (NODE, "missing")
