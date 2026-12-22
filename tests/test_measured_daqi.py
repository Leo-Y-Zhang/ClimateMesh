"""The independent-label comparison: UK-AIR parsing, daily indices and counts."""
from __future__ import annotations

import gzip
import struct
from datetime import date, datetime, timezone

import pytest

from scripts import check_measured_daqi as check
from scripts import measured_daqi as md

HEADER = ('Data supplied by UK-AIR on 30/4/2025\nAll Data GMT hour ending \n'
          'Status: R =Ratified P=Provisional,P*=As supplied\n,,London Test,,,,,,\n'
          'Date,time,"PM<sub>2.5</sub> particulate matter (Hourly measured)",status,unit,'
          '"Nitrogen dioxide",status,unit,"Ozone",status,unit\n \n')


def _csv(day, pm25, no2, ozone):
    lines = [f"{day:%d-%m-%Y},{h:02d}:00,{'' if p is None else p},R,ugm-3 (Ref.eq),"
             f"{n},R,ugm-3,{o},P,ugm-3" for h, p, n, o in zip(range(1, 25), pm25, no2, ozone)]
    return "\n".join(lines) + "\n"


def _rdata(name, columns):
    """An RData file holding one data frame of numbers, as R's save() writes it."""
    def ints(*values):
        return struct.pack(f">{len(values)}i", *values)

    def text(value):
        return ints(9, len(value)) + value.encode()

    def cell(tag, value):                      # one tagged pairlist cell
        return ints(1026, 1) + text(tag) + value

    reals = [ints(14, len(v)) + struct.pack(f">{len(v)}d", *v) for v in columns.values()]
    names = ints(16, len(columns)) + b"".join(text(c) for c in columns)
    frame = ints(787, len(columns)) + b"".join(reals) + cell("names", names) + ints(254)
    return gzip.compress(b"RDX3\nX\n" + ints(3, 0, 0, 5) + b"UTF-8" + cell(name, frame) + ints(254))


def test_parses_hour_ending_gmt_columns_and_keeps_gaps():
    day = date(2024, 3, 4)
    text = HEADER + _csv(day, [10.0] * 23 + [None], [20.0] * 24, [30.0] * 24)
    parsed = md.parse_site_csv(text)
    assert parsed["supplied"] == "Data supplied by UK-AIR on 30/4/2025"
    assert parsed["days"][day]["pm2_5"][:2] == [10.0, 10.0]
    assert parsed["days"][day]["pm2_5"][23] is None          # 24:00 row, blank value
    assert set(parsed["days"][day]) == {"pm2_5", "nitrogen_dioxide", "ozone"}
    assert parsed["statuses"] == {"R": 47, "P": 24}   # 23 PM2.5 + 24 NO2; ozone provisional
    assert "pm2_5 ugm-3 (Ref.eq)" in parsed["units"]


def test_site_day_uses_daily_pm_mean_and_names_the_driver():
    day = date(2024, 3, 5)
    text = HEADER + _csv(date(2024, 3, 4), [5.0] * 24, [20.0] * 24, [30.0] * 24) + \
        _csv(day, [40.0] * 24, [20.0] * 24, [30.0] * 24)
    result = md.site_day_index(md.parse_site_csv(text), day)
    assert result["index"] == 4 and result["driver"] == ["pm2_5"]
    assert md.site_day_index(md.parse_site_csv(text), date(2024, 3, 9)) is None

    # The same hours through the RData files UK-AIR still publishes give the same
    # site-day; a file that lacks an hour, or is cut short, is refused.
    start = datetime(2024, 1, 1, tzinfo=timezone.utc).timestamp()
    hours = [start + 3600 * i for i in range(366 * 24)]
    of_day = [(datetime.fromtimestamp(h, timezone.utc).date() == day) for h in hours]
    columns = {"date": hours, "PM2.5": [40.0 if d else 5.0 for d in of_day],
               "NO2": [20.0] * len(hours), "O3": [30.0] * len(hours), "ws": [1.0] * len(hours)}
    parsed = check.parse(_rdata("CLL2_2024", columns), "CLL2", 2024)
    assert md.site_day_index(parsed, day) == result
    assert parsed["days"][date(2024, 3, 4)]["pm2_5"] == [5.0] * 24
    columns["PM2.5"][of_day.index(True)] = float("nan")          # R's missing value
    assert check.parse(_rdata("CLL2_2024", columns), "CLL2", 2024)["days"][day]["pm2_5"][:2] == [None, 40.0]
    whole = _rdata("CLL2_2024", columns)
    short = _rdata("CLL2_2024", {name: values[:-1] for name, values in columns.items()})
    for broken in (short, whole[:len(whole) // 2], b"<html>404</html>", _rdata("KC1_2024", columns)):
        with pytest.raises(check.Unusable):
            check.parse(broken, "CLL2", 2024)


def test_confusion_counts_and_rates():
    def day(measured, alerts):
        return {"measured": {"all_sites": measured, "background": measured},
                "smog_alert_node_hours": {"round_3": alerts}}
    days = [day(5, 3), day(4, 0), day(2, 1), day(3, 0), day(2, 0), day(None, 4)]
    c = md.confusion(days, "all_sites", "round_3")
    assert (c["hits"], c["misses"], c["false_alarms"], c["correct_quiet"]) == (1, 1, 1, 2)
    assert c["days"] == 5 and c["excluded_days_without_measurements"] == 1
    assert c["hit_rate"] == 0.5 and c["false_alarm_ratio"] == 0.5
    assert c["false_alarm_rate"] == round(1 / 3, 4)
    assert md.confusion([day(2, 0)], "all_sites", "round_3")["hit_rate"] is None
    high = md.confusion(days, "all_sites", "round_3", threshold=7)
    assert (high["hits"], high["false_alarms"], high["measured_at_or_above"]) == (0, 2, 0)
    assert md.THRESHOLDS == {"moderate_or_worse": 4, "high_or_worse": 7}
