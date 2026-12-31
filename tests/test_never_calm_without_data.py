"""Missing or impossible data is never read as "calm".

A sensor goes quiet, blind or wrong exactly when the water comes. Each test
here is one row of the table at the top of sensors/leaf_adapter.py, or the same
rule for the Vernier sensor, the rain count and the engine loop: the score of a
place never falls because a number stopped coming, somebody is told to check
the sensor, and a healthy dry sensor raises nothing.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import run
from backend.risk_engine import _water_sub, compute_all, risk_level
from dashboard.accessibility import spoken_summary
from dashboard.formatting import name_list, no_reading_line
from dashboard.leaf_panel import leaf_panel, read_status
from dashboard.street_helpers import no_reading_words
from data.database import get_alerts, get_latest_readings_per_node
from scripts import leaf_check
from sensors import leaf_adapter
from sensors import vernier_adapter as va
from sensors.api_adapter import _water_level_proxy
from sensors.base import validate_reading
from sensors.leaf_adapter import (
    CALM_LEVEL_M, MAX_LEVEL_M, LeafError, LeafNodeAdapter, depth_level, depth_problem,
)
from sensors.simulated_adapter import SimulatedAdapter
from sensors.vernier_adapter import VernierAdapter
from tests.leaf_fakes import echo_for, leaf_payload, logic
from tests.test_leaf_adapter import NODE, Clock, make_config, node_reading

GONE = LeafError("no complete answer within 0.5 s")


class Leaf:
    """A leaf under a tap: each step is one answer (or silence) and one poll of the hub."""

    def __init__(self, tmp_path, base=None):
        self.clock, self.day, self.answer = Clock(), "2026-12-15", None
        self.seq, self.boot = 0, "0a1b2c3d"
        self.path = tmp_path / "leaf_status.json"
        self.hub = LeafNodeAdapter(make_config(), base or SimulatedAdapter(demo=True),
                                   fetch_body=self._fetch, clock=self.clock,
                                   status_path=self.path, today=lambda: self.day)

    def _fetch(self):
        if isinstance(self.answer, Exception):
            raise self.answer
        return json.dumps(self.answer).encode()

    def poll(self, answer, after=2.0):
        """Wait, answer, poll; returns the node's reading."""
        self.clock.t += after
        self.answer = answer
        reading = node_reading(self.hub.read_all("normal", 0.0))
        validate_reading(reading)
        return reading

    def depth(self, cm, after=2.0, **changes):
        self.seq += 1
        return self.poll(leaf_payload(depth=cm, seq=self.seq, boot_id=self.boot,
                                      **{"day": self.day, **changes}), after)

    def blind(self, status, after=2.0, **changes):
        self.seq += 1
        answer = leaf_payload(seq=self.seq, boot_id=self.boot, distance_cm=None, depth_cm=None,
                              **{"day": self.day, **changes})
        answer["health"].update(distance=status, pings_valid=0)
        return self.poll(answer, after)

    def moved(self, distance=150.0, after=2.0):
        return self.depth(0.0, after, distance_cm=distance)

    def silent(self, after):
        return self.poll(GONE, after)

    def messages(self):
        return [message for node, message in self.hub.sensor_problems() if node == NODE]


@pytest.fixture
def leaf(tmp_path):
    return Leaf(tmp_path)


def level_at(cm):
    return pytest.approx(depth_level("river", cm, make_config()), abs=0.001)


def flood(leaf, *depths):
    """Measure each depth once and the last one twice: a depth counts from the second on."""
    for cm in (*depths, depths[-1]):
        reading = leaf.depth(cm)
    return reading


# --- The table, row by row -----------------------------------------------------------

def test_rising_water_that_blinds_the_sensor_is_the_highest_level(leaf, detector):
    flood(leaf, 0, 4, 6, 8)
    reading = leaf.blind("too_close")
    assert reading["water_level"] == MAX_LEVEL_M
    assert (reading["source"], reading["quality_flag"]) == ("hardware", "estimated")
    risk = next(r for r in compute_all(leaf.hub.read_all("normal", 0.0), detector)
                if r["node_id"] == NODE)
    assert risk["level"] == "WARNING"
    assert risk["explanation"].startswith("Check the sensor at")      # one sensor, no flood advice
    assert len(leaf.messages()) == 1 and "may be the water" in leaf.messages()[0]


@pytest.mark.parametrize("status", ["no_echo", "too_far", "no_signal"])
def test_a_drowned_sensor_stays_at_the_highest_level_whatever_it_says_next(leaf, status):
    flood(leaf, 0, 4, 8)
    leaf.blind("too_close")
    assert leaf.blind(status)["water_level"] == MAX_LEVEL_M
    assert leaf.moved()["water_level"] == MAX_LEVEL_M
    reading = leaf.silent(3600)
    assert (reading["water_level"], reading["quality_flag"]) == (MAX_LEVEL_M, "stale")
    assert flood(leaf, 1.0)["water_level"] == MAX_LEVEL_M
    assert leaf.depth(1.0)["water_level"] == level_at(1.0)     # it measures again: three in a row
    assert leaf.messages() == []


def test_too_close_on_a_dry_sensor_is_a_sensor_to_check_never_a_flood(leaf):
    leaf.depth(0.0)
    dry = leaf.depth(0.4)
    for _ in range(7):                                  # a leaf or an insect: 14 seconds
        reading = leaf.blind("too_close")
        assert reading["water_level"] == dry["water_level"] < CALM_LEVEL_M
        assert reading["quality_flag"] == "estimated"
    assert leaf.blind("too_close")["quality_flag"] == "stale"
    for _ in range(22):
        leaf.blind("too_close")
    assert leaf.messages() == []                        # 60 s since the first: nobody is called
    reading = leaf.blind("too_close")
    assert reading["quality_flag"] == "missing" and reading["source"] == "demo"
    leaf.blind("too_close")
    message, = leaf.messages()
    assert message.startswith("Check the sensor at Regent's Canal")
    assert "right in front of it" in message and "do not know" in message


def test_steady_or_falling_water_behind_a_leaf_keeps_its_level(leaf):
    flood(leaf, 9, 8, 7, 6)
    assert leaf.blind("too_close")["water_level"] == level_at(6)
    reading = leaf.blind("too_close", after=300)
    assert (reading["water_level"], reading["quality_flag"]) == (level_at(6), "stale")
    flood(leaf, 6.9)                                    # 0.9 cm is not a rise
    assert leaf.blind("too_close")["water_level"] == level_at(6.9)


def test_rising_means_within_the_last_ten_minutes(leaf):
    for cm in (3.0, 3.3, 3.6, 3.9, 4.2, 4.2):
        leaf.depth(cm, after=200)
    assert leaf.blind("too_close")["water_level"] == level_at(4.2)
    flood(leaf, 4.2, 5.2)
    assert leaf.blind("too_close")["water_level"] == MAX_LEVEL_M


# --- One lone echo decides nothing ------------------------------------------------------

@pytest.mark.parametrize("then", ["too_close", "no_echo", "silent", "dry"])
def test_one_echo_above_a_dry_floor_decides_nothing(leaf, then):
    flood(leaf, 0.0)
    levels = {leaf.depth(25.0)["water_level"]}              # an insect crosses the beam ...
    for _ in range(60):                                     # ... and sits down on the sensor
        reading = (leaf.silent(2) if then == "silent" else
                   leaf.depth(0.0) if then == "dry" else leaf.blind(then))
        levels.add(reading["water_level"])
    assert max(levels) < CALM_LEVEL_M and leaf.hub.state == ("live" if then == "dry" else "fallback")
    assert len(leaf.messages()) == (0 if then == "dry" else 1)


def test_lone_echoes_far_apart_do_not_add_up(leaf):
    flood(leaf, 0.0)
    for _ in range(5):
        assert leaf.depth(25.0)["water_level"] < CALM_LEVEL_M
        for _ in range(8):
            assert leaf.blind("too_close")["water_level"] < CALM_LEVEL_M
    assert len(leaf.messages()) == 1                                  # check the sensor


def test_a_flood_counts_one_reading_later_even_if_every_other_round_hears_nothing(leaf):
    calm = flood(leaf, 0.0)["water_level"]
    assert leaf.depth(12.0)["water_level"] == calm
    assert leaf.depth(12.0)["water_level"] == level_at(12.0)          # 2 seconds later
    leaf.blind("no_echo")
    leaf.depth(14.0)
    leaf.blind("no_echo")
    assert leaf.depth(14.0)["water_level"] == level_at(14.0)


@pytest.mark.parametrize("gap", [16, 20, 40, 60])
def test_a_flood_measured_only_now_and_then_is_seen(leaf, gap):
    """30 cm of water, one depth every 16 to 60 s and no echo in between: the second depth that agrees counts."""
    flood(leaf, 0, 0)
    for _ in range(3):
        for _ in range(gap // 2 - 1):
            leaf.blind("too_far")
        reading = leaf.depth(30)
    assert reading["water_level"] == level_at(30)
    for _ in range(gap // 2 - 1):
        assert leaf.blind("too_far")["water_level"] == level_at(30)


@pytest.mark.parametrize("second, apart, counts", [(14.9, 40, True), (15.2, 40, False), (12.0, 62, False)])
def test_two_lone_depths_count_up_to_3_cm_and_60_s_apart(leaf, second, apart, counts):
    flood(leaf, 0, 0)
    leaf.blind("no_echo")
    assert leaf.depth(12.0)["water_level"] < CALM_LEVEL_M
    for _ in range(apart // 2 - 1):
        leaf.blind("no_echo")
    assert (leaf.depth(second)["water_level"] == level_at(12.0)) == counts


def test_depths_now_and_then_that_do_not_agree_are_a_sensor_to_check(leaf):
    """A lone depth that does not count must not start the minute of "check the sensor" again."""
    flood(leaf, 0, 0)
    for cm in (12, 30, 4, 22, 9, 35):
        for _ in range(9):
            leaf.blind("too_far")
        assert leaf.depth(cm)["water_level"] <= CALM_LEVEL_M
    assert leaf.messages() == ["Check the sensor at Regent's Canal (Little Venice): it sees nothing in "
                               "range. We do not know if there is water there now."]
    leaf.depth(0)
    leaf.depth(0)
    assert leaf.messages() == []


def test_a_lone_echo_does_not_send_the_same_alert_in_other_words(leaf):
    """An alert in new words goes out at once, not after 15 minutes: an insect with stray echoes sent 50 more a day."""
    flood(leaf, 0, 0)
    for _ in range(35):
        leaf.blind("too_close")
    first = leaf.messages()
    assert len(first) == 1
    leaf.depth(20.0)
    assert leaf.messages() == first


def test_the_first_depth_after_a_start_of_the_hub_counts_at_once(leaf):
    assert leaf.depth(12.0)["water_level"] == level_at(12.0)


@pytest.mark.parametrize("status, high", [("too_close", MAX_LEVEL_M), ("no_echo", None)])
def test_stray_dry_echoes_under_water_do_not_end_a_high_level(leaf, status, high):
    high = high or flood(leaf, 0, 4, 8, 12)["water_level"]
    flood(leaf, 0, 4, 8, 12)
    leaf.blind(status)
    for strays in (1, 2, 1, 2):                             # never three in a row
        for _ in range(strays):
            assert leaf.depth(0.0)["water_level"] == high
        assert leaf.blind(status)["water_level"] == high
    assert flood(leaf, 0.0)["water_level"] == high
    assert leaf.depth(0.0)["water_level"] == level_at(0.0)            # the third: it is dry


def test_a_centimetre_that_still_counts_as_dry_is_not_rising_water(tmp_path):
    leaf = Leaf(tmp_path)
    object.__setattr__(leaf.hub.config, "dry_depth_cm", 2.0)
    flood(leaf, 0, 2.0)
    assert leaf.blind("too_close")["water_level"] < CALM_LEVEL_M


@pytest.mark.parametrize("status", ["no_echo", "too_far", "no_signal", "moved"])
def test_no_depth_after_water_keeps_the_last_level(leaf, status):
    blind = leaf.moved if status == "moved" else lambda after: leaf.blind(status, after)
    flood(leaf, 0, 6, 12)
    assert blind(after=2)["quality_flag"] == "estimated"
    assert blind(after=20)["quality_flag"] == "stale"
    assert leaf.messages() == []
    reading = blind(after=3600)
    assert (reading["water_level"], reading["quality_flag"]) == (level_at(12), "stale")
    message, = leaf.messages()
    assert "stays at a high level" in message


def test_a_leaf_that_falls_silent_in_a_flood_keeps_its_level(leaf, detector):
    before = flood(leaf, 0, 6, 12)
    for after in (30, 40, 86400):                       # 30 s, 70 s, a day later
        reading = leaf.silent(after)
        assert reading["water_level"] == before["water_level"]
        assert (reading["source"], reading["quality_flag"]) == ("hardware", "stale")
        risk = next(r for r in compute_all(leaf.hub.read_all("normal", 0.0), detector)
                    if r["node_id"] == NODE)
        assert risk["level"] == "WARNING"
    message, = leaf.messages()
    assert "stopped answering" in message and "stays at a high level" in message
    assert leaf.hub.state == "held"
    flood(leaf, 0.0)
    assert leaf.depth(0.0)["water_level"] < CALM_LEVEL_M          # only a depth ends it
    assert leaf.messages() == []


def test_a_dry_leaf_that_falls_silent_is_missing_and_somebody_is_told(leaf):
    leaf.depth(0.0)
    leaf.silent(59)
    assert leaf.messages() == []
    reading = leaf.silent(2)
    assert (reading["source"], reading["quality_flag"]) == ("demo", "missing")
    message, = leaf.messages()
    assert "stopped answering" in message and "do not know" in message


def test_the_normal_source_takes_over_when_it_is_higher(leaf):
    flood(leaf, 0, 4)
    leaf.silent(70)
    assert leaf.hub.state == "held"
    reading = node_reading(leaf.hub.read_all("flood", 0.0))
    assert reading["water_level"] > level_at(4).expected
    assert (reading["source"], reading["quality_flag"]) == ("demo", "missing")
    assert "do not know" in leaf.messages()[0]


def test_a_sensor_that_was_never_right_is_not_called_dry(leaf):
    reading = leaf.blind("too_close")
    assert (reading["source"], reading["quality_flag"]) == ("demo", "missing")
    leaf.blind("too_close", after=61)
    assert "right in front of it" in leaf.messages()[0]
    silent = Leaf(leaf.path.parent)
    assert silent.silent(60)["quality_flag"] == "missing" and silent.messages() == []
    silent.silent(1)
    assert "not answered yet" in silent.messages()[0]


def test_a_probe_does_not_call_a_blind_leaf_hardware(leaf):
    leaf.answer = leaf_payload(distance_cm=None, depth_cm=None)
    leaf.answer["health"].update(distance="no_signal", pings_valid=0)
    assert leaf.hub.probe() is False and leaf.hub.source == "demo"


# --- A knocked sensor ------------------------------------------------------------------

def test_a_knocked_sensor_gives_no_depth(leaf):
    node = logic.LeafNode("Pico", "0123abcd", 50.0, 0.2794)      # the firmware's own answer
    node.tick(0, "2026-12-15", 1)
    node.measure([echo_for(150.0)] * 5, 0, clock="ntp")
    answer = node.payload(500)
    assert (answer["depth_cm"], answer["health"]["distance"]) == (0.0, "ok")
    assert depth_problem(answer) == "moved"
    leaf.depth(0.0)
    assert leaf.moved(after=61)["quality_flag"] == "missing"
    leaf.moved(after=61)
    assert "may have been knocked" in leaf.messages()[0]


@pytest.mark.parametrize("dry, distance, problem", [
    (50.0, 55.0, None), (50.0, 55.1, "moved"),        # a tenth of the dry distance
    (20.0, 23.0, None), (20.0, 23.1, "moved"),        # but 3 cm at the least
    (50.0, 48.0, None), (400.0, 440.0, None),
])
def test_cold_air_and_ripples_are_not_a_knock(dry, distance, problem):
    answer = leaf_payload(dry_distance_cm=dry, distance_cm=distance)
    assert depth_problem(answer) == problem


# --- Rain that goes back ----------------------------------------------------------------

RAIN_30 = {"rain_today_mm": 30.0}
WET = pytest.approx(_water_level_proxy("river", 30.0))


def test_rain_counted_before_the_leaf_restarts_still_counts(leaf):
    assert leaf.depth(0.0, **RAIN_30)["water_level"] == WET
    leaf.boot, leaf.seq = "deadbeef", 0                 # a brown-out in the storm
    assert leaf.depth(0.0)["water_level"] == WET
    more = leaf.depth(0.0, rain_today_mm=2.0)["water_level"]
    assert more == pytest.approx(_water_level_proxy("river", 32.0))
    assert leaf.depth(0.0, rain_today_mm=1.0)["water_level"] == (   # the count jumps back
        pytest.approx(_water_level_proxy("river", 33.0)))


def test_a_new_day_starts_the_rain_again(leaf):
    leaf.depth(0.0, **RAIN_30)
    leaf.day = "2026-12-16"
    yesterday = leaf.depth(0.0, day="2026-12-15", **RAIN_30)      # the leaf's clock is behind
    assert yesterday["water_level"] == _water_level_proxy("river", 0.0)
    assert leaf.depth(0.0)["water_level"] == _water_level_proxy("river", 0.0)
    assert leaf.depth(0.0, day="2026-12-17", **RAIN_30)["water_level"] < CALM_LEVEL_M


def test_a_clock_on_another_day_does_not_throw_the_rain_away(leaf):
    leaf.depth(0.0, rain_today_mm=10.0)
    for _ in range(31):                                 # 60 s: midnight on two clocks
        reading = leaf.depth(0.0, day="2026-12-16", **RAIN_30)
        assert reading["water_level"] == pytest.approx(_water_level_proxy("river", 10.0))
    assert leaf.messages() == []
    reading = leaf.depth(0.0, day="2026-12-16", **RAIN_30)
    assert reading["water_level"] == WET
    assert "clock shows another day" in leaf.messages()[0]


def test_a_stuck_rain_gauge_is_reported(leaf):
    stuck = {**leaf_payload()["health"], "rain_switch": "stuck_closed"}
    leaf.depth(0.0, health=stuck)
    leaf.depth(0.0, after=60, health=stuck)
    assert leaf.messages() == []
    reading = leaf.depth(0.0, after=1, health=stuck)
    assert reading["quality_flag"] == "estimated"       # the depth is still measured
    assert "rain gauge is stuck" in leaf.messages()[0]


def test_heavy_rain_still_counts_when_the_depth_is_gone(leaf):
    leaf.blind("no_echo")
    reading = leaf.blind("no_echo", **RAIN_30)
    assert reading["water_level"] == WET
    assert (reading["source"], reading["quality_flag"]) == ("hardware", "stale")


def test_the_calm_level_is_where_the_engine_starts_to_score():
    assert _water_sub(CALM_LEVEL_M) == 0 < _water_sub(CALM_LEVEL_M + 0.01)


# --- The Vernier sensor -------------------------------------------------------------------

# Wind, wind chill, temperature, heat index, humidity, pressure.
CALM = [3.2, 11.0, 12.5, 12.5, 60.0, 1015.0]
HOT = [2.0, 38.0, 38.0, 41.0, 40.0, 1015.0]
GALE = [28.0, 5.0, 12.0, 12.0, 60.0, 1015.0]
NAN = math.nan
CENTRAL = "CENTRAL-LDN"


class Station:
    def __init__(self, monkeypatch):
        monkeypatch.setattr(va, "detect", lambda: {
            "any_physical_sensor_detected": True, "summary": "stand-in"})
        monkeypatch.setattr(VernierAdapter, "_open_device", lambda self: self_device)
        self_device = self
        self.clock, self.values = Clock(), CALM
        self.adapter = VernierAdapter(hardware_node_id=CENTRAL)
        self.adapter._clock = self.clock

    def read(self):
        return self.values

    def poll(self, values, after=2.0):
        self.clock.t += after
        self.values = values
        reading = node_reading(self.adapter.read_all("none", 0.0), CENTRAL)
        validate_reading(reading)
        return reading


@pytest.fixture
def station(monkeypatch):
    return Station(monkeypatch)


def changed(values, index, value):
    return [value if i == index else v for i, v in enumerate(values)]


@pytest.mark.parametrize("bad", [NAN, math.inf, None, "n/a", 2000.0, -2000.0])
@pytest.mark.parametrize("index", [0, 2, 4, 5])
def test_a_channel_without_a_number_is_missing_not_calm(station, index, bad):
    assert station.poll(CALM)["quality_flag"] == "estimated"
    reading = station.poll(changed(CALM, index, bad))
    assert (reading["source"], reading["quality_flag"]) == ("simulation", "missing")
    assert station.adapter.sensor_problems() == []
    station.poll(changed(CALM, index, bad), after=61)
    (node, message), = station.adapter.sensor_problems()
    assert node == CENTRAL and message.startswith("Check the sensor at")
    assert ("wind", None, "temperature", None, "humidity", "pressure")[index] in message
    station.poll(CALM)
    assert station.adapter.sensor_problems() == []


@pytest.mark.parametrize("values, channel, worth", [(HOT, "temperature", 38.0),
                                                    (GALE, "wind_speed", 28.0)])
@pytest.mark.parametrize("after", [None, [NAN] * 6])
def test_a_station_lost_in_a_heatwave_or_a_gale_keeps_its_last_values(station, values, channel,
                                                                    worth, after):
    station.poll(values)
    for seconds in (2, 70, 86400):
        reading = station.poll(after, after=seconds)
        assert reading[channel] == worth
        assert (reading["source"], reading["quality_flag"]) == ("hardware", "stale")
    assert "high level" in station.adapter.sensor_problems()[0][1]
    assert station.poll(CALM)[channel] < worth


def test_the_simulation_takes_over_when_it_is_higher(station):
    station.poll([2.0, 31.0, 31.0, 31.0, 40.0, 1015.0])
    station.poll(None)
    assert station.poll(None, after=70)["source"] == "hardware"
    assert "high level" in station.adapter.sensor_problems()[0][1]
    reading = node_reading(station.adapter.read_all("heatwave", 600.0), CENTRAL)
    assert reading["temperature"] > 31.0
    assert (reading["source"], reading["quality_flag"]) == ("simulation", "missing")
    assert "do not know" in station.adapter.sensor_problems()[0][1]


def test_a_broken_thermometer_does_not_hide_a_new_gale(station):
    station.poll(CALM)
    reading = station.poll(changed(GALE, 2, NAN))
    assert reading["wind_speed"] == 28.0 and reading["temperature"] == 12.5
    assert (reading["source"], reading["quality_flag"]) == ("hardware", "stale")


def test_worked_out_channels_without_a_number_are_worked_out_here(station):
    reading = station.poll([3.2, NAN, 12.5, None, 60.0, 1015.0])
    assert (reading["source"], reading["quality_flag"]) == ("hardware", "estimated")
    assert math.isfinite(reading["wind_chill"]) and math.isfinite(reading["heat_index"])


def test_a_laptop_with_no_station_raises_nothing(monkeypatch):
    adapter = VernierAdapter(hardware_node_id=CENTRAL)
    assert adapter.hardware_ready is False
    adapter.read_all("none", 0.0)
    monkeypatch.setattr(adapter, "_clock", lambda: 1e9)
    assert adapter.sensor_problems() == []


def test_a_leaf_over_a_station_reports_both(station, tmp_path):
    leaf = Leaf(tmp_path, base=station.adapter)
    station.poll(None)
    station.clock.t += 61
    leaf.silent(61)
    assert [node for node, _ in leaf.hub.sensor_problems()] == [NODE, CENTRAL]


# --- The engine ---------------------------------------------------------------------------

def test_the_alert_says_check_the_sensor_once_a_quarter_hour(leaf):
    leaf.depth(0.0)
    leaf.silent(61)
    raised: dict = {}
    assert run.raise_sensor_alerts(leaf.hub, raised, now=0.0) == 1
    assert run.raise_sensor_alerts(leaf.hub, raised, now=899.0) == 0
    assert run.raise_sensor_alerts(leaf.hub, raised, now=900.0) == 1
    alert = get_alerts(1)[0]
    assert (alert["node_id"], alert["alert_type"], alert["source"]) == (
        NODE, "sensor-check", "hardware")
    assert "Look for a sensor that is blocked" in alert["playbook"]


def test_a_lost_sensor_does_not_use_up_the_engines_own_alert(leaf, detector):
    leaf.depth(0.0)
    leaf.silent(61)
    run.raise_sensor_alerts(leaf.hub, {}, now=0.0)
    leaf.depth(12.0)                                                 # back, and it sees a flood
    leaf.answer = leaf_payload(depth=12.0, seq=50, day=leaf.day)
    assert run.run_once(leaf.hub, detector, "normal", 0.0)["alerts"] == 1
    alert = get_alerts(1)[0]
    assert (alert["alert_type"], alert["severity"]) == ("sensor-check", "warning")


def test_one_cycle_of_the_engine_raises_it_too(leaf, detector):
    leaf.depth(0.0)
    leaf.clock.t += 61
    leaf.answer = GONE
    assert run.run_once(leaf.hub, detector, "normal", 0.0)["alerts"] == 1


class OneNumberShort:
    source = "api"

    def read_all(self, scenario="none", tick=0.0):
        readings = SimulatedAdapter(demo=True).read_all("normal", 0.0)
        readings[0]["temperature"] = NAN
        return readings


def test_a_reading_with_a_number_missing_is_stored_as_missing(detector):
    run.run_once(OneNumberShort(), detector, "normal", 0.0)
    flags = [r["quality_flag"] for r in get_latest_readings_per_node()]
    assert sorted(set(flags)) == ["missing", "ok"] and flags.count("missing") == 1


def test_the_engine_loop_raises_it_and_flags_missing_numbers(leaf, monkeypatch):
    leaf.depth(0.0)
    leaf.clock.t += 61
    leaf.answer = GONE
    broken = leaf.hub._base.read_all

    def one_number_short(scenario, tick):
        readings = broken(scenario, tick)
        next(r for r in readings if r["node_id"] == "RIVER-LEA")["humidity"] = NAN
        return readings

    monkeypatch.setattr(leaf.hub._base, "read_all", one_number_short)

    async def one_tick(seconds):
        raise asyncio.CancelledError

    monkeypatch.setattr(run.asyncio, "sleep", one_tick)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(run._sensor_loop(leaf.hub, "normal", True, 2.0))
    assert [a["alert_type"] for a in get_alerts()] == ["sensor-check"]
    stored = {r["node_id"]: r["quality_flag"] for r in get_latest_readings_per_node()}
    assert stored["RIVER-LEA"] == stored[NODE] == "missing"


def test_a_dry_healthy_leaf_raises_nothing_all_day(leaf, detector):
    for i in range(400):
        blip = i % 9 == 8                               # one bad measurement now and then
        reading = leaf.blind("too_close") if blip else leaf.depth((i % 3) / 10)
        assert reading["water_level"] < CALM_LEVEL_M
        assert reading["quality_flag"] == "estimated"
        assert leaf.messages() == []
    assert all(risk_level(r["score"]) == "SAFE"
               for r in compute_all(leaf.hub.read_all("normal", 0.0), detector))


# --- The words on the screens ----------------------------------------------------------------

def test_a_place_without_a_reading_is_named_and_not_called_safe():
    rows = [{"node_id": "CAMDEN", "quality_flag": "ok"},
            {"node_id": NODE, "quality_flag": "stale"},
            {"node_id": "BRIXTON", "quality_flag": "missing"}]
    line = no_reading_line(rows)
    assert "Regent's Canal and Brixton" in line and "Camden" not in line
    assert "SAFE does not mean that it is safe" in line
    assert no_reading_line(rows[:1]) == ""
    assert name_list(["A"]) == "A"
    assert name_list(["A", "B", "C"]) == "A, B and C"
    assert name_list(["A", "B", "C", "D"]) == "A, B, C and 1 more place"
    assert name_list(["A", "B", "C", "D", "E"]) == "A, B, C and 2 more places"


def test_the_spoken_summary_does_not_say_nothing_needs_action():
    row = {"node_id": NODE, "quality_flag": "missing", "level": "SAFE", "score": 0.0}
    speech = spoken_summary([row])
    assert "Nothing needs action" not in speech
    assert "no good reading now from Regent's Canal" in speech
    assert all(len(sentence.split()) < 20 for sentence in speech.split("."))
    assert spoken_summary([dict(row, quality_flag="ok")]).startswith("Nothing needs action now.")


@pytest.mark.parametrize("flag, level, source, said, unsaid", [
    ("missing", "SAFE", "demo", "have the sensor checked", "score"),
    ("stale", "WARNING", "hardware", "The last score was high: WARNING", "feed"),
    ("stale", "SAFE", "api", "live weather feed does not answer", "sensor"),
])
def test_the_street_screen_says_the_sensor_is_lost(flag, level, source, said, unsaid):
    now = datetime.now(timezone.utc)
    stamp = (now - timedelta(seconds=30)).isoformat()
    row = {"node_id": NODE, "timestamp": stamp, "risk_timestamp": stamp, "level": level,
           "quality_flag": flag, "source": source}
    heading, words = no_reading_words(row, now)
    assert heading == "No good reading from Regent's Canal"
    assert words.startswith("We cannot say that it is safe") and said in words
    assert unsaid not in words
    assert no_reading_words(dict(row, quality_flag="estimated"), now) is None
    old = (now - timedelta(seconds=31)).isoformat()
    assert no_reading_words(dict(row, timestamp=old), now) is None      # the engine stopped
    assert no_reading_words(dict(row, timestamp=None), now) is None


def test_the_pages_show_it(leaf, detector):
    from streamlit.testing.v1 import AppTest

    def page(name, **query):
        path = Path(__file__).resolve().parents[1] / "dashboard" / name
        at = AppTest.from_file(str(path), default_timeout=120)
        at.session_state["auto_refresh"] = False
        for key, value in query.items():
            at.query_params[key] = value
        at.run()
        assert not at.exception, [e.message for e in at.exception]
        return at

    leaf.depth(0.0)
    run.run_once(leaf.hub, detector, "normal", 0.0)
    at = page("app.py")
    assert not any("No good reading" in w.value for w in at.warning)
    assert any("Nothing to act on" in s.value for s in at.success)

    leaf.clock.t += 61
    leaf.answer = GONE
    run.run_once(leaf.hub, detector, "normal", 0.0)
    at = page("app.py")
    assert any("No good reading now from Regent's Canal" in w.value for w in at.warning)
    assert not any("Nothing to act on" in s.value for s in at.success)
    assert any("Check the sensor at Regent's Canal" in str(d.value) for d in at.dataframe)
    text = " ".join(m.value for m in page("street.py", node=NODE).markdown)
    assert "No good reading from Regent&#x27;s Canal" in text
    assert "is the engine running" not in text and "<h1>SAFE" not in text
    assert "is the engine running" in " ".join(
        m.value for m in page("street.py", node="NOWHERE").markdown)


@pytest.mark.parametrize("last, status, after, words", [
    (0, "too_close", 2, "goes by the last depths"),
    (0, "too_close", 20, "flagged stale"),
    (12, "no_echo", 90, "keeps the last high level"),
    (0, "no_signal", 90, "normal source, flagged missing"),
])
def test_the_leaf_panel_explains_an_answer_without_a_depth(leaf, last, status, after, words):
    leaf.depth(last)
    leaf.blind(status, after)
    panel = leaf_panel(read_status(leaf.path))
    assert panel["tone"] == "warning"
    assert "answers, but gives no water depth" in panel["headline"]
    assert words in panel["headline"]


def test_hostile_text_reaches_the_page_as_plain_text_or_not_at_all(leaf):
    """The status holds the last problem, and two of them quote the answer: a strange field's
    name, and the number behind HTTP."""
    leaf.depth(4)
    for name, words in (("note", "unexpected field 'note'"), ("\ud800", r"unexpected field '\ud800'")):
        leaf.poll({**leaf_payload(depth=4, seq=9, boot_id=leaf.boot, day=leaf.day), name: 1}, after=20.0)
        status = read_status(leaf.path)
        assert status["last_error"] == words
        assert words in leaf_panel(status)["headline"]
    for word in (b"\x1b[1m\x00", b"**500**", b"5000", b"\xff"):
        with pytest.raises(leaf_adapter.LeafError, match="^not an HTTP answer$"):
            leaf_adapter._http_body(b"HTTP/1.0 " + word + b" OK\r\n\r\n{}", 4096)


def test_the_leaf_panel_explains_a_kept_level_and_a_knock(leaf):
    flood(leaf, 0, 12)
    leaf.silent(90)
    status = read_status(leaf.path)
    assert status["water_level_m"] == level_at(12) and status["water_from"] == "depth"
    assert "the water was up, so its node keeps the last level" in leaf_panel(status)["headline"]
    leaf.moved()
    panel = leaf_panel(read_status(leaf.path))
    assert "may have been knocked" in panel["headline"]
    assert dict(r.values() for r in panel["rows"])["Water depth"].startswith("no depth")


def test_the_one_shot_check_does_not_pass_a_blind_leaf(monkeypatch):
    answer = leaf_payload(distance_cm=150.0)
    monkeypatch.setattr(leaf_check, "fetch", lambda *a: json.dumps(answer).encode())
    lines: list[str] = []
    assert leaf_check.check(make_config(), out=lines.append) == 1
    text = os.linesep.join(lines)
    assert "none (moved)" in text and "cannot measure the water depth" in text
