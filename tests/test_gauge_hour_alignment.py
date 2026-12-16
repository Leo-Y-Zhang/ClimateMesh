"""Round 3.1: an EA quarter-hour joins the hour it closes, on the grid's own labels.

EA stamps the END of each 15-minute period, and an Open-Meteo hour H holds the
hour before H. Round 3 found that the fixtures' hour labels are UTC (Open-Meteo
applied the GMT offset of the request day to the whole series), so a gauge hour
is labelled in UTC to replace exactly the grid hour it stands in for. The rule
is the rain-gap study's hour_end_for_stamp, imported rather than copied.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from scripts import rain_gap
from sensors.history_adapter import HistoryAdapter
from simulation import replay
from simulation.replay_io import read_json

FLOOD = replay.ROOT / "data" / "history" / "flood-2021-07-12.json"


def putney_report():
    _, reports = replay.select_gauges(read_json(FLOOD))
    return next(r for r in reports if r["label"] == "Putney Heath")


def test_replay_uses_the_rain_gap_hour_rule():
    assert replay.hour_end_for_stamp is rain_gap.hour_end_for_stamp


def test_quarter_hours_join_the_hour_they_close():
    hours = [f"2021-07-12T{h:02d}:00" for h in range(24)]
    stamps = {"2021-07-12T00:00:00": 1.0,   # closes 23:45-00:00 UTC: the hour labelled 00:00
              "2021-07-12T14:00:00": 2.0,   # closes 13:45-14:00: the hour labelled 14:00
              "2021-07-12T14:15:00": 4.0,   # opens the hour labelled 15:00
              "2021-07-12T15:00:00": 8.0,   # closes the hour labelled 15:00
              "2021-07-12T23:15:00": 16.0}  # the hour ending 00:00 on 13 July: outside
    gauge = {"readings": [{"t_utc": t, "mm": mm, "quality": "Good"} for t, mm in stamps.items()]}
    hourly, counts, outside = replay.local_gauge_hours(gauge, hours)
    assert (hourly[0], counts[0]) == (1.0, 1)
    assert (hourly[14], counts[14]) == (2.0, 1)
    assert (hourly[15], counts[15]) == (12.0, 2)
    assert outside == 16.0 and sum(counts) == 4


def test_putney_peak_hour_is_the_rain_gap_studys_31_29_mm():
    report = putney_report()
    assert report["used"] and report["nearest_node"] == "PUTNEY"
    assert (report["peak_hour"], report["peak_hour_mm"]) == ("2021-07-12T16:00", 31.29)
    study = read_json(replay.ROOT / "evidence" / "rain-gap" / "summary.json")["putney"]["hours"][0]
    assert (study["hour_end"], study["gauge_mm"]) == ("2021-07-12T16:00:00Z", 31.29)


def test_every_complete_putney_hour_matches_the_rain_gap_table():
    report = putney_report()
    derived = rain_gap.read_derived()
    first = rain_gap.parse_utc(derived["axis"]["first_hour_end"])
    gauge = next(g for g in derived["gauges"] if g["label"] == "Putney Heath")
    hours = read_json(FLOOD)["hours"]
    complete = [i for i, n in enumerate(report["readings_per_hour"]) if n == 4]
    assert len(complete) == 23
    for i in complete:
        j = int((rain_gap.parse_utc(hours[i]) - first) // rain_gap.HOUR)
        assert gauge["status"][j] == "G"
        assert report["hourly_mm"][i] == gauge["mm"][j], hours[i]


def test_rain_since_midnight_is_summed_exactly_on_every_python():
    # The aligned Putney Heath hours reach exactly 5.05 mm by 15:00. A plain float
    # sum gives 5.050000000000001 on Python 3.11 (water 0.6535... rounds to 0.654)
    # and 5.05 on 3.12+ (0.653); math.fsum gives 5.05 on every version.
    report = putney_report()
    adapter = HistoryAdapter(FLOOD, {"PUTNEY": report["hourly_mm"]})
    row = next(r for r in adapter.read_hour(15) if r["node_id"] == "PUTNEY")
    assert row["water_level"] == 0.653


def grid_labels_are_utc(fixture):
    """Open-Meteo labels a series with the London offset of the request day."""
    retrieved = datetime.fromisoformat(fixture["provenance"]["grid"]["retrieved_utc"])
    return ZoneInfo("Europe/London").utcoffset(retrieved) == timedelta(0)


def test_the_flood_grid_was_fetched_on_gmt_so_its_labels_are_utc():
    # The premise of labelling gauge hours in UTC. A re-fetch during BST would
    # shift every grid label by an hour and must revisit local_gauge_hours.
    assert grid_labels_are_utc(read_json(FLOOD))
    assert not grid_labels_are_utc({"provenance": {"grid": {"retrieved_utc": "2027-07-01T12:00:00+00:00"}}})
