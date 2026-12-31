"""A sensor that says "dry" and is wrong, or that is forgotten in a restart, and what somebody is told.

Everything here is a simulation: no frozen sensor has been seen on a real leaf yet.
"""

from __future__ import annotations

import json
import math
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from dashboard.leaf_panel import leaf_panel, read_status
from sensors.leaf_adapter import CALM_LEVEL_M
from tests.test_leaf_adapter import NODE
from tests.test_never_calm_without_data import Leaf, flood, level_at

HOUR = 3600


@pytest.fixture
def leaf(tmp_path):
    return Leaf(tmp_path)


def frozen(leaf, seconds, every=60):
    """The sensor answers with new numbers, and always with the same distance."""
    for _ in range(int(seconds / every)):
        reading = leaf.depth(0.1, every)
    return reading


# --- Frozen at one distance ------------------------------------------------------------------

def test_a_distance_that_never_moves_for_two_days_is_no_reading_of_a_dry_place(leaf):
    assert frozen(leaf, 48 * HOUR - 60)["quality_flag"] == "estimated"
    assert leaf.messages() == []
    reading = frozen(leaf, 240)
    assert (reading["quality_flag"], reading["source"]) == ("missing", "demo")
    message, = leaf.messages()
    assert "has not moved by a millimetre for two days" in message
    assert "do not know if there is water" in message
    assert "may be stuck" in leaf_panel(read_status(leaf.path))["headline"]
    leaf.blind("no_echo", 20)
    assert frozen(leaf, 60)["quality_flag"] == "missing"            # no echo in between frees nothing


def test_time_without_an_answer_does_not_make_a_sensor_frozen(leaf):
    for _ in range(5):
        leaf.depth(0.1, 20 * HOUR)
    assert leaf.depth(0.1)["quality_flag"] == "estimated"


def test_a_millimetre_starts_the_two_days_again(leaf):
    frozen(leaf, 47 * HOUR)
    leaf.depth(0.2, 20)
    assert frozen(leaf, 47 * HOUR)["quality_flag"] == "estimated"


def test_a_sensor_frozen_in_a_flood_keeps_its_level(leaf):
    high = flood(leaf, 0, 4, 8, 12, 12)["water_level"]
    for _ in range(48 * 60 + 5):
        reading = leaf.depth(12.0, 60)
    assert (reading["water_level"], reading["quality_flag"]) == (high, "stale")
    assert leaf.messages()[0].endswith("stays at a high level until the sensor can measure again.")


def test_a_flood_after_a_wrong_frozen_is_seen_with_the_second_depth(leaf):
    """What a false alarm costs: a healthy sensor on very still ground, and then the water comes."""
    assert frozen(leaf, 49 * HOUR)["quality_flag"] == "missing"
    leaf.depth(6.0)
    reading = leaf.depth(9.0)
    assert reading["quality_flag"] == "estimated" and level_at(6.0) == reading["water_level"]
    assert leaf.messages() == []


def test_a_healthy_sensor_is_not_called_frozen_in_three_days_of_still_air(leaf):
    """No jitter at all: only the air moves the distance, 0.09 cm for each degree at 50 cm.

    A day of 1.5 degrees; what recorded weather gives is in PRINCIPLES.md."""
    for i in range(3 * 24 * 60):
        air = 0.75 * math.sin(2 * math.pi * i / 1440)
        distance = round(50.0 - 0.09 * air, 1)
        reading = leaf.depth(0.0, 60, distance_cm=distance,
                             depth_cm=max(0.0, round(50.0 - distance, 1)))
        assert reading["water_level"] < CALM_LEVEL_M and leaf.messages() == []


# --- The hub restarts ------------------------------------------------------------------------

def restarted(old, tmp_path):
    """The same place after the hub has started again: only the status file is left."""
    new = Leaf(tmp_path)
    new.seq = old.seq
    return new


def test_a_level_from_before_a_restart_is_kept_and_never_called_fresh(leaf, tmp_path):
    high = flood(leaf, 0, 4, 8, 12, 12)["water_level"]
    leaf.silent(3 * HOUR)
    for _ in range(2):                                              # and after a second restart
        leaf = restarted(leaf, tmp_path)
        reading = leaf.silent(2)
        assert (reading["water_level"], reading["quality_flag"]) == (high, "stale")
        assert leaf.hub.probe() is False
    leaf.silent(61)
    today = datetime.now(ZoneInfo("Europe/London"))
    assert f"What it last measured is from {today.day} {today:%b %Y}, " in leaf.messages()[0]
    headline = leaf_panel(read_status(leaf.path))["headline"]
    assert "keeps the last level measured, from " in headline and "unknown" not in headline
    assert "stays at a high level" in leaf.messages()[0]


def test_a_level_measured_a_second_before_the_restart_is_old_as_well(leaf, tmp_path):
    flood(leaf, 0, 12, 12)
    assert restarted(leaf, tmp_path).silent(2)["quality_flag"] == "stale"


def test_a_sensor_under_water_is_still_under_water_after_a_restart(leaf, tmp_path):
    flood(leaf, 0, 2, 4, 6)
    leaf.blind("too_close")
    leaf = restarted(leaf, tmp_path)
    assert leaf.silent(2)["water_level"] == 8.0
    assert leaf.blind("too_close")["water_level"] == 8.0
    for _ in range(2):
        assert leaf.depth(0.0)["water_level"] == 8.0                # stray echoes under water
    assert leaf.depth(0.0)["water_level"] < CALM_LEVEL_M            # the third in a row: dry


def test_water_that_was_rising_before_the_restart_and_covers_the_sensor_after_it(leaf, tmp_path):
    flood(leaf, 0, 2, 4, 6)
    assert restarted(leaf, tmp_path).blind("too_close")["water_level"] == 8.0


def test_the_first_depth_after_a_restart_still_raises_a_level_at_once(leaf, tmp_path):
    flood(leaf, 0, 4, 4)
    assert level_at(12.0) == restarted(leaf, tmp_path).depth(12.0)["water_level"]


def test_the_first_depth_after_a_restart_is_live_only_if_it_is_not_lower(leaf, tmp_path):
    high = flood(leaf, 0, 12, 12)["water_level"]
    file = leaf.path.read_bytes()
    assert restarted(leaf, tmp_path).depth(12.0)["quality_flag"] == "estimated"
    leaf.path.write_bytes(file)
    reading = restarted(leaf, tmp_path).depth(0.0)                  # one lone "dry" echo
    assert (reading["water_level"], reading["quality_flag"]) == (high, "stale")


def test_rain_counted_before_the_restart_still_counts_today(leaf, tmp_path):
    high = leaf.depth(0.0, rain_today_mm=60.0)["water_level"]
    assert high > CALM_LEVEL_M
    again = restarted(leaf, tmp_path)
    assert (again.silent(2)["water_level"], again.hub.state) == (high, "held")
    assert again.depth(0.0, rain_today_mm=60.0)["water_level"] == high    # not counted twice


def test_yesterdays_rain_is_not_read_back(leaf, tmp_path):
    leaf.day = "2026-12-14"
    assert leaf.depth(0.0, rain_today_mm=60.0)["water_level"] > CALM_LEVEL_M
    assert restarted(leaf, tmp_path).silent(2)["quality_flag"] == "missing"


def test_an_old_dry_is_not_read_back_and_a_healthy_leaf_is_live_at_once(leaf, tmp_path):
    flood(leaf, 0.3)
    file = leaf.path.read_bytes()
    assert restarted(leaf, tmp_path).silent(2)["quality_flag"] == "missing"
    leaf.path.write_bytes(file)
    assert restarted(leaf, tmp_path).depth(0.1)["quality_flag"] == "estimated"


def test_a_frozen_sensor_is_still_frozen_after_a_restart(leaf, tmp_path):
    frozen(leaf, 30 * HOUR)
    again = restarted(leaf, tmp_path)
    assert frozen(again, 17 * HOUR)["quality_flag"] == "estimated"
    assert frozen(again, 2 * HOUR)["quality_flag"] == "missing"
    third = restarted(again, tmp_path)
    assert third.depth(0.1)["quality_flag"] == "missing"            # not dry again for two more days


@pytest.mark.parametrize("spoil", [
    lambda text: "", lambda text: "[" * 5000, lambda text: "[1]", lambda text: '{"kept": 7}',
    lambda text: text.replace('"depth_cm": 12.0, "lowest', '"depth_cm": NaN, "lowest'),
    lambda text: text.replace('"depth_cm": 12.0, "lowest', '"depth_cm": "deep", "lowest'),
    lambda text: text.replace(NODE, "RIVER-LEA"),                   # the leaf stood elsewhere then
    lambda text: text.replace('"still_s": ', f'"still_s": {10 ** 400}, "was": '),    # too long to count on
])
def test_a_damaged_status_file_or_one_of_another_place_is_not_read_back(leaf, tmp_path, spoil):
    flood(leaf, 0, 12, 12, 12)
    text = leaf.path.read_text(encoding="utf-8")
    assert spoil(text) != text
    leaf.path.write_text(spoil(text), encoding="utf-8")
    assert restarted(leaf, tmp_path).silent(2)["quality_flag"] == "missing"


@pytest.mark.parametrize("stamp", ["2099-01-01T00:00:00+00:00", "yesterday", None])
def test_an_unknown_age_is_an_old_age(leaf, tmp_path, stamp):
    """A Pi without the time writes a wrong one: the level counts, as old."""
    high = flood(leaf, 0, 12, 12, 12)["water_level"]
    status = json.loads(leaf.path.read_text(encoding="utf-8"))
    status["kept"]["depth_utc"] = stamp
    leaf.path.write_text(json.dumps(status), encoding="utf-8")
    leaf = restarted(leaf, tmp_path)
    reading = leaf.silent(2)
    assert (reading["water_level"], reading["quality_flag"]) == (high, "stale")
    leaf.silent(61)
    assert "we do not know when" in leaf.messages()[0]
