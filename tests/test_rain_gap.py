"""Rain-gap study: measured EA gauges against the modelled Open-Meteo grid.

Recorded fixtures are real API excerpts from 2020, outside the study period.
No test touches the network.
"""
from __future__ import annotations

import copy
import hashlib
import json
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import pytest

from scripts import rain_gap as rg

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "rain_gap"
UTC = timezone.utc


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def refuse(*args, **kwargs):
        pytest.fail("rain-gap test attempted network access")
    monkeypatch.setattr(urllib.request, "urlopen", refuse)


def at(text):
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


def index_of(text, first="2020-02-27T01:00:00"):
    return int((at(text) - at(first)).total_seconds() // 3600)


# --- Hour aggregation ------------------------------------------------------

def test_each_stamp_closes_its_quarter_hour():
    # A value stamped T is the total for the 15 minutes ending at T.
    assert rg.hour_end_for_stamp(at("2020-08-13T21:15:00")) == (at("2020-08-13T22:00:00"), 0)
    assert rg.hour_end_for_stamp(at("2020-08-13T21:45:00")) == (at("2020-08-13T22:00:00"), 2)
    assert rg.hour_end_for_stamp(at("2020-08-13T22:00:00")) == (at("2020-08-13T22:00:00"), 3)
    assert rg.hour_end_for_stamp(at("2020-08-13T22:15:00")) == (at("2020-08-13T23:00:00"), 0)
    with pytest.raises(ValueError):
        rg.hour_end_for_stamp(at("2020-08-13T22:07:00"))


def test_recorded_ea_excerpt_sums_the_hour_ending_at_each_label():
    readings = rg.read_ea_csv((FIXTURES / "ea_wanstead_2020_excerpt.csv").read_text(encoding="utf-8"))
    assert len(readings) == 20
    first = at("2020-02-27T01:00:00")
    hours = index_of("2020-08-14T00:00:00") + 1
    result = rg.gauge_hours(readings, first, hours)
    status, mm = result["status"], result["mm"]
    assert len(status) == len(mm) == hours

    storm = index_of("2020-08-13T22:00:00")
    # 21:15 0.0 + 21:30 0.2 + 21:45 2.6 + 22:00 9.6: an event hour under the protocol.
    assert (status[storm], mm[storm]) == ("G", 12.4)
    # Labelling hours by their start would have given 2.8 mm here and 11.8 mm an hour later.
    assert status[storm - 1] == "M" and mm[storm - 1] is None   # only the 21:00 stamp is present
    assert status[storm + 1] == "M" and mm[storm + 1] is None   # 22:15 to 22:45 only

    suspect = index_of("2020-02-27T04:00:00")
    assert (status[suspect], mm[suspect]) == ("S", 0.4)
    dry = index_of("2020-05-23T09:00:00")
    assert (status[dry], mm[dry]) == ("G", 0.0)
    missing = index_of("2020-05-23T10:00:00")
    assert (status[missing], mm[missing]) == ("M", None)

    # Every hour without four readings is a gap, never a dry hour.
    assert status.count("M") == hours - 3
    assert all(v is None for s, v in zip(status, mm) if s == "M")
    assert result["counts"]["rows"] == 20
    assert result["counts"]["missing_flag"] == 3


def synthetic(stamp, value, quality="Good"):
    # Synthetic inputs test the rules only; they never become study data.
    return {"dateTime": stamp, "value": value, "quality": quality, "completeness": "", "qcode": ""}


def test_quality_duplicate_and_gap_rules():
    first = at("2021-06-01T01:00:00")
    hour = ["2021-06-01T00:15:00", "2021-06-01T00:30:00", "2021-06-01T00:45:00", "2021-06-01T01:00:00"]

    def status_of(readings):
        out = rg.gauge_hours(readings, first, 1)
        return out["status"], out["mm"][0]

    assert status_of([synthetic(s, 1.0) for s in hour]) == ("G", 4.0)
    assert status_of([synthetic(s, 1.0, q) for s, q in zip(hour, ["Good", "Estimated", "Good", "Good"])]) == ("E", 4.0)
    assert status_of([synthetic(s, 1.0, q) for s, q in zip(hour, ["Unchecked", "Estimated", "Good", "Good"])]) == ("U", 4.0)
    assert status_of([synthetic(s, 1.0, q) for s, q in zip(hour, ["Unchecked", "Suspect", "Good", "Good"])]) == ("S", 4.0)
    assert status_of([synthetic(s, 1.0, q) for s, q in zip(hour, ["Good", "Odd", "Good", "Good"])]) == ("X", 4.0)
    # A Good flag without a value, or a missing quarter, leaves a gap.
    assert status_of([synthetic(s, None if i == 2 else 1.0) for i, s in enumerate(hour)]) == ("M", None)
    assert status_of([synthetic(s, 1.0) for s in hour[:3]]) == ("M", None)
    # An identical repeat is harmless; a conflicting repeat makes the hour unusable.
    assert status_of([synthetic(s, 1.0) for s in hour + hour[:1]]) == ("G", 4.0)
    assert status_of([synthetic(s, 1.0) for s in hour] + [synthetic(hour[0], 3.0)]) == ("M", None)
    # Off-quarter stamps and readings outside the axis are counted, not used.
    out = rg.gauge_hours([synthetic(s, 1.0) for s in hour]
                         + [synthetic("2021-06-01T00:20:00", 5.0), synthetic("2021-06-01T03:00:00", 5.0)],
                         first, 1)
    assert (out["status"], out["mm"]) == ("G", [4.0])
    assert out["counts"]["off_quarter"] == 1 and out["counts"]["outside_axis"] == 1


# --- Grid cells ------------------------------------------------------------

def recorded_grid():
    data = json.loads((FIXTURES / "open_meteo_ifs_2020-08-13.json").read_text(encoding="utf-8"))
    data.pop("_note")
    return data


def test_grid_values_are_labelled_by_the_hour_they_end():
    response = recorded_grid()["Wanstead"]
    first = at("2020-08-13T01:00:00")
    cell, series = rg.grid_series(response, first, 22)
    assert cell == "51.564144,0.000000"
    # The padded axis runs from the hour before the first hour to the hour after the last.
    assert len(series) == 24
    assert series[0] == 0.0                                    # hour ending 00:00
    assert series[1 + index_of("2020-08-13T17:00:00", "2020-08-13T01:00:00")] == 3.5
    assert series[-1] == 0.0                                   # hour ending 23:00
    _, short = rg.grid_series(response, at("2020-08-13T22:00:00"), 3)
    assert short[-1] is None and short[-2] is None             # beyond the response, never invented


def test_each_gauge_gets_the_cell_containing_it_and_shared_cells_must_agree():
    responses = recorded_grid()
    responses["Second gauge in the Wanstead cell"] = copy.deepcopy(responses["Wanstead"])
    first = at("2020-08-13T01:00:00")
    by_gauge, cells = rg.assign_cells(responses, first, 22)
    assert by_gauge["Wanstead"] == by_gauge["Second gauge in the Wanstead cell"] == "51.564144,0.000000"
    assert by_gauge["Luxborough Lane"] == "51.634445,0.000000"
    assert by_gauge["Putney Heath"] == "51.423550,-0.162750"
    assert sorted(cells) == ["51.423550,-0.162750", "51.564144,0.000000", "51.634445,0.000000"]
    assert cells["51.564144,0.000000"]["lat"] == 51.564144

    responses["Second gauge in the Wanstead cell"]["hourly"]["precipitation"][17] = 9.9
    with pytest.raises(ValueError, match="same cell"):
        rg.assign_cells(responses, first, 22)


# --- Metrics -----------------------------------------------------------------

def tiny_protocol(**overrides):
    protocol = json.loads(rg.PROTOCOL_PATH.read_text(encoding="utf-8"))
    for key, value in overrides.items():
        section, name = key.split("__")
        protocol[section][name] = value
    return protocol


def tiny_derived():
    """Two gauges, eight hours ending 2021-07-12T12:00Z onwards; hand-checkable."""
    #            11    12    13    14    15    16    17    18    19 (padded grid axis: 11..20)
    return {
        "axis": {"first_hour_end": "2021-07-12T12:00:00Z", "hours": 8},
        "gauges": [
            {"label": "A", "reference": "A1", "status": "GGGGGGSM",
             "mm": [0.0, 25.0, 12.0, 0.0, 0.4, 31.0, 22.0, None],
             "cells": {"ifs9": "c1", "ukv2": "u1"}},
            {"label": "B", "reference": "B1", "status": "GGGGGGGG",
             "mm": [0.0, 0.0, 0.0, 10.0, 0.0, 0.0, 0.0, 0.0],
             "cells": {"ifs9": "c1", "ukv2": "u2"}},
        ],
        "grids": {
            "ifs9": {"c1": {"lat": 1.0, "lon": 2.0,
                            "mm": [0.0, 0.0, 1.0, 6.0, 0.5, 12.0, 0.0, 6.0, 0.0, 0.0]}},
            "ukv2": {"u1": {"lat": 1.0, "lon": 2.0,
                            "mm": [None, None, None, None, None, None, 20.0, 0.0, 1.0, 0.0]},
                     "u2": {"lat": 1.0, "lon": 2.0,
                            "mm": [None, None, None, None, None, None, 0.0, 0.0, 0.0, 0.0]}},
        },
    }


def test_threshold_metrics_by_hand():
    protocol = tiny_protocol()
    table = rg.gauge_hour_table(tiny_derived(), ["Good"])
    rows = table.for_model("ifs9")
    # Gauge A hours ending 13:00 (25 mm, grid 1.0), 14:00 (12, 6.0), 17:00 (31, 0.0);
    # gauge B hour ending 15:00 (10, 0.5).
    ten = rg.threshold_summary(rows, 10.0, protocol)
    assert ten["n"] == 4 and ten["gauges"] == 2 and ten["event_days"] == 1 and ten["clock_hours"] == 4
    assert ten["grid_below_low"] == {"k": 3, "share": 0.75}
    # Timing tolerance: 13:00 sees 6.0 at 14:00; 17:00 sees 6.0 at 18:00; 15:00 sees 12.0 at 16:00.
    assert ten["grid_below_low_all_3h"] == {"k": 0, "share": 0.0}
    twenty = rg.threshold_summary(rows, 20.0, protocol)
    assert twenty["n"] == 2 and twenty["grid_below_low"] == {"k": 2, "share": 1.0}
    assert twenty["distributions"]["gauge_mm"]["p50"] == 28.0
    assert twenty["distributions"]["ratio"]["max"] == 0.04
    assert twenty["distributions"]["difference_mm"]["min"] == 24.0
    empty = rg.threshold_summary(rows, 40.0, protocol)
    assert empty["n"] == 0 and empty["grid_below_low"] == {"k": 0, "share": None}
    assert empty["distributions"]["gauge_mm"]["p50"] is None


def test_quality_sample_and_two_sided_checks():
    protocol = tiny_protocol()
    rows = rg.gauge_hour_table(tiny_derived(), ["Good", "Estimated", "Suspect", "Unchecked"]).for_model("ifs9")
    # The Suspect hour ending 18:00 (22 mm, grid 6.0) joins the sensitivity sample.
    assert rg.threshold_summary(rows, 20.0, protocol)["n"] == 3

    good = rg.gauge_hour_table(tiny_derived(), ["Good"]).for_model("ifs9")
    # 14 Good gauge-hours: gauge >= 10 at A 13:00, A 14:00, A 17:00, B 15:00 (grid 1, 6, 0, 0.5);
    # grid >= 10 only at 16:00, where A measured 0.4 mm and B 0 mm.
    table = rg.contingency(good, [10.0])
    assert table["10.0"] == {"both": 0, "gauge_only": 4, "grid_only": 2, "neither": 8,
                             "hit_rate": 0.0, "frequency_bias": 0.5, "false_alarm_ratio": 1.0}
    reverse = rg.reverse_check(good, protocol)
    # Grid >= 5 mm: A 14:00 (12 mm), A 16:00 (0.4), B 14:00, B 16:00 and B 18:00 (all 0).
    assert reverse["5.0"] == {"n": 5, "gauge_dry": {"k": 3, "share": 0.6},
                              "gauge_near_dry": {"k": 4, "share": 0.8},
                              "gauge_below_mirror": {"k": 4, "share": 0.8}}
    assert reverse["20.0"]["n"] == 0 and reverse["20.0"]["gauge_dry"]["share"] is None


def test_second_model_is_compared_on_the_same_gauge_hours_only():
    both = rg.gauge_hour_table(tiny_derived(), ["Good"]).for_models("ukv2", "ifs9", first_hour_end="2021-07-12T17:00:00Z")
    # Hours ending 17:00 to 19:00 only: A's 17:00 (its 18:00 is Suspect, 19:00 a gap) and B's three.
    assert both.gauge_mm.tolist() == [31.0, 0.0, 0.0, 0.0]
    assert both.grid["ukv2"].tolist() == [20.0, 0.0, 0.0, 0.0]
    assert both.grid["ifs9"].tolist() == [0.0, 0.0, 6.0, 0.0]


def test_bootstrap_resamples_whole_days_and_is_seeded():
    import numpy as np
    flags = np.array([True, True, False, True, False, False])
    days = np.array([0, 0, 0, 1, 2, 2])
    one = rg.bootstrap_share(flags, days, resamples=2000, seed=7, interval=0.95)
    assert one == rg.bootstrap_share(flags, days, resamples=2000, seed=7, interval=0.95)
    assert 0.0 <= one[0] <= 0.5 <= one[1] <= 1.0
    assert rg.bootstrap_share(np.array([True, True]), np.array([3, 4]), 500, 1, 0.95) == (1.0, 1.0)
    assert rg.bootstrap_share(np.array([], dtype=bool), np.array([], dtype=int), 500, 1, 0.95) == (None, None)


def test_thresholds_are_read_from_the_protocol():
    protocol = tiny_protocol(events__thresholds_mm=[7.0, 11.0], metrics__grid_low_mm=0.75)
    protocol["metrics"]["headline"]["threshold_mm"] = 7.0
    summary, _ = rg.analyse(tiny_derived(), protocol, "0" * 64)
    assert list(summary["primary"]["ifs9"]["thresholds"]) == ["7.0", "11.0"]
    assert summary["headline"]["threshold_mm"] == 7.0
    assert summary["headline"]["grid_low_mm"] == 0.75
    # 25 mm (grid 1.0), 12 mm (grid 6.0), 31 mm (grid 0.0), 10 mm (grid 0.5): 0.0 and 0.5 are below 0.75.
    assert summary["headline"]["k"] == 2 and summary["headline"]["n"] == 4


# --- Committed evidence ------------------------------------------------------

def test_committed_summary_was_computed_under_the_committed_protocol():
    protocol = json.loads(rg.PROTOCOL_PATH.read_text(encoding="utf-8"))
    summary = json.loads((rg.EVIDENCE / "summary.json").read_text(encoding="utf-8"))
    assert summary["protocol"]["sha256"] == hashlib.sha256(rg.PROTOCOL_PATH.read_bytes()).hexdigest()
    assert list(summary["primary"]["ifs9"]["thresholds"]) == [str(t) for t in protocol["events"]["thresholds_mm"]]
    assert summary["headline"]["threshold_mm"] == protocol["metrics"]["headline"]["threshold_mm"]
    assert summary["headline"]["grid_low_mm"] == protocol["metrics"]["grid_low_mm"]
    assert summary["data"]["gauges"] == len(protocol["gauges"]["stations"])
    assert summary["data"]["hours"] == protocol["period"]["hours"]


def test_committed_evidence_reproduces_offline():
    protocol, sha = rg.load_protocol()
    derived = rg.read_derived()
    summary, events = rg.analyse(derived, protocol, sha)
    committed = json.loads((rg.EVIDENCE / "summary.json").read_text(encoding="utf-8"))
    assert json.loads(rg.json_text(summary)) == committed
    assert rg.events_csv(events) == (rg.EVIDENCE / "event_hours.csv").read_text(encoding="utf-8")
    assert rg.render_report(summary) == (rg.EVIDENCE / "report.md").read_text(encoding="utf-8")
    manifest = json.loads((rg.EVIDENCE / "sha256.json").read_text(encoding="utf-8"))
    for name in ("hourly.json.gz", "protocol.json", "summary.json", "event_hours.csv", "report.md"):
        assert manifest["files"][name] == hashlib.sha256((rg.EVIDENCE / name).read_bytes()).hexdigest()
