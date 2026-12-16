"""The UK Daily Air Quality Index, computed exactly as Defra publishes it.

Breakpoints and averaging periods:
https://uk-air.defra.gov.uk/air-pollution/daqi?view=more-info (one tab per pollutant).
Rounding and data-capture rules: Defra (2013) "Update on Implementation of the
Daily Air Quality Index". Each table below was copied from those pages, so a
typo in the module fails here rather than on a judge's screen.
"""
from __future__ import annotations

import math

import pytest

from sensors import daqi

# Index 1..10 ranges in integer ug/m3, copied from UK-AIR (checked 15 Dec 2026).
DEFRA_TABLES = {
    "ozone": ((0, 33), (34, 66), (67, 100), (101, 120), (121, 140), (141, 160),
              (161, 187), (188, 213), (214, 240), (241, None)),
    "nitrogen_dioxide": ((0, 67), (68, 134), (135, 200), (201, 267), (268, 334),
                         (335, 400), (401, 467), (468, 534), (535, 600), (601, None)),
    "sulphur_dioxide": ((0, 88), (89, 177), (178, 266), (267, 354), (355, 443),
                        (444, 532), (533, 710), (711, 887), (888, 1064), (1065, None)),
    "pm2_5": ((0, 11), (12, 23), (24, 35), (36, 41), (42, 47), (48, 53),
              (54, 58), (59, 64), (65, 70), (71, None)),
    "pm10": ((0, 16), (17, 33), (34, 50), (51, 58), (59, 66), (67, 75),
             (76, 83), (84, 91), (92, 100), (101, None)),
}


@pytest.mark.parametrize("pollutant", sorted(DEFRA_TABLES))
def test_every_published_band_edge(pollutant):
    for index, (low, high) in enumerate(DEFRA_TABLES[pollutant], start=1):
        assert daqi.pollutant_index(pollutant, low) == index, (pollutant, low)
        if high is not None:
            assert daqi.pollutant_index(pollutant, high) == index, (pollutant, high)
            assert daqi.pollutant_index(pollutant, high + 1) == index + 1, (pollutant, high + 1)
    assert daqi.pollutant_index(pollutant, 5000) == 10


def test_averaging_periods_match_defra():
    assert daqi.AVERAGING_HOURS == {"ozone": 8, "nitrogen_dioxide": 1, "sulphur_dioxide": 1,
                                    "pm2_5": 24, "pm10": 24}
    assert set(daqi.POLLUTANTS) == set(DEFRA_TABLES)
    # The longest window is 24 hours, so 23 earlier hours complete the first mean.
    assert daqi.LEAD_IN_HOURS == 23


def test_rounding_is_half_up_and_only_once():
    # Defra's own example: 50.486 rounds to 50, never 50.5 then 51.
    assert daqi.round_half_up(50.486) == 50
    assert daqi.round_half_up(50.5) == 51       # half up, not Python's half to even
    assert daqi.round_half_up(35.5) == 36
    assert daqi.pollutant_index("pm2_5", 35.49) == 3
    assert daqi.pollutant_index("pm2_5", 35.5) == 4
    assert daqi.pollutant_index("pm10", 50.4) == 3   # a PM10 daily mean of 50 is still Low
    assert daqi.pollutant_index("pm10", -0.4) == 1    # small negative instrument noise is Low


@pytest.mark.parametrize("value", [None, math.nan, math.inf, "n/a"])
def test_missing_concentrations_have_no_index(value):
    assert daqi.pollutant_index("ozone", value) is None


def test_running_means_need_three_quarters_of_the_window():
    hours = [10.0] * 24
    assert daqi.running_means(hours, 8)[7] == 10.0
    assert daqi.running_means(hours, 8)[5] == 10.0          # 6 of 8 hours exist: enough
    assert daqi.running_means(hours, 8)[4] is None          # 5 of 8: below 75 % capture
    gappy = [10.0, None, 30.0, None, 50.0, 70.0, None, 90.0]
    # 5 valid of 8 is below the 6 Defra requires; 6 of 8 is enough.
    assert daqi.running_means(gappy, 8)[7] is None
    gappy[1] = 20.0
    assert daqi.running_means(gappy, 8)[7] == pytest.approx(sum([10, 20, 30, 50, 70, 90]) / 6)
    day = [12.0] * 18 + [None] * 6
    assert daqi.running_means(day, 24)[23] == 12.0          # 18 of 24 is exactly 75 %
    day[0] = None
    assert daqi.running_means(day, 24)[23] is None


def test_hourly_index_uses_each_pollutants_own_average_and_takes_the_highest():
    n = 30
    hourly = {
        "nitrogen_dioxide": [10.0] * n,
        "sulphur_dioxide": [2.0] * n,
        # One ozone hour of 300 is diluted by its 8-hour mean to 55 -> index 2.
        "ozone": [20.0] * 29 + [300.0],
        # PM2.5 at 40 for the last 24 hours: 24-hour mean 40 -> index 4 (Moderate).
        "pm2_5": [5.0] * 6 + [40.0] * 24,
        "pm10": [10.0] * n,
    }
    series = daqi.index_series(hourly)
    assert len(series) == n
    assert series[-1] == 4
    # On the first hour only the one-hour NO2 and SO2 means exist; that is why
    # fixtures carry lead-in hours before the first scored hour.
    first = daqi.hourly_detail(hourly, 0)
    assert series[0] == 1 and first["pm2_5"] is None and first["ozone"] is None
    detail = daqi.hourly_detail(hourly, n - 1)
    assert detail["ozone"] == 2 and detail["pm2_5"] == 4 and detail["nitrogen_dioxide"] == 1


def test_brief_example_2025_03_03_is_low_not_poor():
    """PM2.5 about 31 and NO2 about 81 ug/m3: EAQI calls this 'Poor' (71), DAQI 3 'Low'."""
    n = 24
    hourly = {"pm2_5": [31.0] * n, "nitrogen_dioxide": [81.0] * n, "ozone": [20.0] * n,
              "pm10": [40.0] * n, "sulphur_dioxide": [3.0] * n}
    assert daqi.index_series(hourly)[-1] == 3
    assert daqi.band(3) == "Low"


def test_partial_pollutant_sets_use_what_is_measured():
    # Many monitoring sites measure only some pollutants; the index is the
    # highest of those available, never invented for the missing ones.
    hourly = {"nitrogen_dioxide": [250.0] * 3, "ozone": [None] * 3}
    assert daqi.index_series(hourly) == [4, 4, 4]
    assert daqi.index_series({"ozone": [None] * 3}) == [None, None, None]


def test_bands_and_wording_use_defras_words():
    assert [daqi.band(i) for i in range(1, 11)] == (
        ["Low"] * 3 + ["Moderate"] * 3 + ["High"] * 3 + ["Very High"])
    assert daqi.index_text(8) == "air quality index 8 of 10 (High)"
    assert daqi.index_text(10) == "air quality index 10 of 10 (Very High)"
    assert daqi.clamp_index(0.2) == 1 and daqi.clamp_index(10.4) == 10 and daqi.clamp_index(6.5) == 7


def test_health_advice_is_quoted_from_the_government_page():
    advice = daqi.HEALTH_ADVICE
    assert set(advice) == {"Low", "Moderate", "High", "Very High"}
    assert advice["Low"]["general"].startswith(
        "For most people, short term exposure to low levels of air pollution is not an issue.")
    assert "try to reduce your exposure to air pollution" in advice["Moderate"]["general"]
    assert advice["High"] == advice["Very High"]      # gov.uk gives one text for both
    assert advice["High"]["general"].startswith("Try to reduce your exposure to air pollution")
    assert "adapt physically demanding activities outdoors" in advice["High"]["at_risk"]
    assert daqi.HEALTH_ADVICE_URL.startswith("https://www.gov.uk/government/publications/")


def test_retrospective_daily_index_follows_defras_daily_rules():
    """Measured days use daily means for PM, the day's highest hourly NO2 and SO2,
    and the day's highest 8-hour ozone mean, never the running PM mean."""
    previous = {"ozone": [100.0] * 7, "pm2_5": [None] * 7, "nitrogen_dioxide": [None] * 7,
                "pm10": [None] * 7, "sulphur_dioxide": [None] * 7}
    day = {"ozone": [100.0] * 24,
           # A 3-hour PM2.5 spike: daily mean 23.0 (index 2) although hours reach 100.
           "pm2_5": [12.0] * 21 + [100.0, 100.0, 100.0],
           "nitrogen_dioxide": [50.0] * 23 + [210.0],   # one hour of 210 -> Moderate (4)
           "pm10": [20.0] * 17 + [None] * 7,            # 17 of 24 hours: no valid daily mean
           "sulphur_dioxide": [5.0] * 24}
    result = daqi.daily_index(day, previous)
    assert result["pollutants"] == {"ozone": 3, "pm2_5": 2, "nitrogen_dioxide": 4,
                                    "pm10": None, "sulphur_dioxide": 1}
    assert result["index"] == 4 and result["band"] == "Moderate"


# --- The live adapter ----------------------------------------------------------

def _live(monkeypatch, air_for_node, current="2026-12-15T09:30"):
    from datetime import datetime, timedelta

    from config.nodes import NODES
    start = datetime(2026, 12, 14)   # past_days=1: yesterday and today, 48 hours
    times = [(start + timedelta(hours=i)).isoformat(timespec="minutes") for i in range(48)]
    weather = {"current": {"time": current, "temperature_2m": 8, "relative_humidity_2m": 80,
                           "wind_speed_10m": 3, "pressure_msl": 1015},
               "hourly": {"time": times[24:], "precipitation": [0.0] * 24}}
    calls = []

    def get(url, params, timeout):
        calls.append((url, params))
        return [weather if "forecast" in url else air_for_node(times) for _ in NODES]

    monkeypatch.setattr("sensors.api_adapter._http_get_json", get)
    from sensors.api_adapter import ApiAdapter
    return ApiAdapter().read_all(), calls


def test_live_air_quality_is_the_daqi_for_the_current_hour(monkeypatch):
    def air(times):
        # PM2.5 is 40 for the 24 hours to 09:00 (index 4, Moderate); the 500s
        # after 09:00 are forecast hours and must never enter the mean.
        return {"hourly": {"time": times, "pm2_5": [5.0] * 10 + [40.0] * 24 + [500.0] * 14,
                           "pm10": [10.0] * 48, "nitrogen_dioxide": [20.0] * 48,
                           "ozone": [30.0] * 48, "sulphur_dioxide": [2.0] * 48}}

    readings, calls = _live(monkeypatch, air)
    assert {r["air_quality"] for r in readings} == {4.0}
    assert all(r["quality_flag"] == "estimated" and r["source"] == "api" for r in readings)
    params = next(p for url, p in calls if "air-quality" in url)
    assert set(params["hourly"].split(",")) == set(daqi.POLLUTANTS)
    assert params["past_days"] == 1          # the running means need yesterday's hours
    assert "current" not in params and "european_aqi" not in params["hourly"]


def test_live_air_quality_without_data_uses_the_labelled_placeholder(monkeypatch):
    readings, _ = _live(monkeypatch, lambda times: {"hourly": {"time": times}})
    assert {r["air_quality"] for r in readings} == {float(daqi.PLACEHOLDER_INDEX)}
