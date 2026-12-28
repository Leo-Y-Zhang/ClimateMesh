"""The leaf's rain against an official gauge: the arithmetic, the rule and the privacy."""

from __future__ import annotations

import json
import random
import re
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from scripts import leaf_collect, leaf_compare, rain_gap

UTC = timezone.utc
FIRST = datetime(2027, 1, 18, tzinfo=UTC)             # the leaf goes outside at midnight
HOUR = timedelta(hours=1)
PLACE = {"latitude": 51.4321, "longitude": -0.2794, "mm_per_tip": 0.2794}
MEASURE = "http://environment.data.gov.uk/hydrology/id/measures/{}-rainfall-t-900-mm-qualified"


def row(number, end, tips=0, boot=1, uptime=None, switch="ok"):
    return {"diary": "0a1b2c3d", "line": number, "boot": boot, "tips": tips, "rain_switch": switch,
            "time_utc": end and end.strftime("%Y-%m-%dT%H:%M:%SZ"), "time_from": "node",
            "uptime_s": 300 * number if uptime is None else uptime, "distance_cm": "50.0",
            "depth_cm": "0.0", "pings_good": 5, "pings": 5, "distance_state": "ok"}


def diary(tips_by_line, first=FIRST):
    return [row(i, first + i * timedelta(minutes=5), tips)
            for i, tips in enumerate(tips_by_line, 1)]


# --- The leaf's hours ------------------------------------------------------------------

def test_twelve_lines_make_an_hour():
    hours, unused = leaf_compare.leaf_hours(diary([1] * 12 + [0] * 11 + [3] + [1] * 11))
    assert hours == {FIRST + HOUR: 12, FIRST + 2 * HOUR: 3}          # the third is not whole
    assert unused == {"no_time": 0, "long_stretch": 0}


def test_a_line_a_second_late_still_belongs_to_its_hour():
    rows = diary([0] * 11 + [2] + [0] * 12)
    rows[11]["time_utc"] = "2027-01-18T01:00:01Z"
    assert leaf_compare.leaf_hours(rows)[0] == {FIRST + HOUR: 2, FIRST + 2 * HOUR: 0}


def test_an_hour_with_a_power_cut_a_lost_line_or_a_stuck_switch_does_not_count():
    rows = diary([1] * 60)
    del rows[14]                                      # hour 2: a line is lost
    for r in rows[29:]:                               # hour 3: the power was off for four minutes
        r["boot"], r["uptime_s"] = 2, r["uptime_s"] - 9240
    rows[40]["rain_switch"] = "stuck_closed"          # hour 4
    hours, _ = leaf_compare.leaf_hours(rows)
    assert hours == {FIRST + HOUR: 12, FIRST + 5 * HOUR: 12}


@pytest.mark.parametrize("lost, whole", [((), True), ((2,), False), ((3,), False), ((1,), False),
                                         ((1, 2), False), ((24,), True)])
def test_a_line_lost_soon_after_a_start_leaves_its_hour_open(lost, whole):
    rows = [r for r in diary([1] * 24) if r["line"] not in lost]
    assert (FIRST + HOUR in leaf_compare.leaf_hours(rows)[0]) is whole


def test_lines_lost_across_a_restart_leave_their_hour_open():
    rows = diary([1] * 36)
    for r in rows[14:]:                               # a restart that itself took no time
        r["boot"], r["uptime_s"] = 2, r["uptime_s"] - 14 * 300
    assert FIRST + 2 * HOUR in leaf_compare.leaf_hours(rows)[0]
    del rows[14]                                      # its first line is lost
    assert FIRST + 2 * HOUR not in leaf_compare.leaf_hours(rows)[0]


def test_tips_nobody_can_place_are_counted_apart():
    rows = diary([0] * 12 + [5] + [0] * 11 + [7] + [0] * 11)
    rows[12]["time_utc"] = ""
    del rows[13:23]
    for number, r in enumerate(rows[13:], 14):        # one line for almost an hour
        r["line"] = number
    rows[13]["tips"] = 4
    hours, unused = leaf_compare.leaf_hours(rows)
    assert unused["no_time"] == 5 and hours[FIRST + HOUR] == 0
    assert FIRST + 2 * HOUR not in hours and hours[FIRST + 3 * HOUR] == 7


# --- The official gauge --------------------------------------------------------------------

def ea_csv(start, quarters, quality="Unchecked"):
    lines = ['"measure","dateTime","date","value","completeness","quality","qcode"']
    for i, mm in enumerate(quarters, 1):
        end = start + i * timedelta(minutes=15)
        lines.append(f'"m","{end:%Y-%m-%dT%H:%M:%S}","{end:%Y-%m-%d}","{mm}","","{quality}",""')
    return "\n".join(lines) + "\n"


@pytest.fixture
def agency(monkeypatch):
    """A stand-in for the agency's interface; ``agency.csv[name]`` is a gauge's file."""
    class Agency:
        csv: dict = {}
        asked: list = []

        def get(self, url, params, **_):
            self.asked.append((url, params))
            if url.endswith("stations.json"):
                items = [{"label": name, "lat": lat, "long": lon, "stationReference": f"{name}-TP",
                          "measures": [{"@id": MEASURE.format(name)}]}
                         for name, lat, lon in (("Far Hill", 51.60, -0.30), ("Dead", 51.433, -0.28),
                                                ("Near Weir", 51.45, -0.25))]
                items.append({"label": "River only", "lat": 51.43, "long": -0.28, "measures": []})
                return url, json.dumps({"items": items}).encode()
            name = url.split("/measures/")[1].split("-rainfall")[0]
            head, *lines = self.csv.get(name, ea_csv(FIRST, [])).splitlines()
            asked = [line for line in lines                   # as the real one: max-date is left out
                     if params["mineq-date"] <= line.split('"')[5] < params["max-date"]]
            return url, "\n".join([head, *asked, ""]).encode()

    agency = Agency()
    agency.csv, agency.asked = {}, []
    monkeypatch.setattr(rain_gap, "http_get", agency.get)
    return agency


def test_the_nearest_gauge_that_measured_is_taken_and_the_place_is_sent_roughly(agency):
    agency.csv = {"Near Weir": ea_csv(FIRST, [0.2] * 4 * 48), "Far Hill": ea_csv(FIRST, [1] * 200),
                  "Dead": ea_csv(FIRST, [0.2] * 4 * 23)}      # it stopped before half of the time
    gauge, hours = leaf_compare.find_gauge(PLACE, FIRST + HOUR, FIRST + 48 * HOUR)
    assert gauge["label"] == "Near Weir" and gauge["km"] == pytest.approx(2.9, abs=0.2)
    assert len(hours) == 48 and hours[FIRST + HOUR] == pytest.approx(0.8)
    sent = json.dumps(agency.asked)
    assert '"lat": "51.4", "long": "-0.3"' in sent and "51.43" not in sent and "0.27" not in sent


def test_the_hours_around_midnight_are_asked_for_too(agency):
    agency.csv = {"Near Weir": ea_csv(FIRST - HOUR, [0.2] * 4 * 26)}
    first, last = FIRST, FIRST + 24 * HOUR            # both end at midnight
    hours = leaf_compare.official_hours(MEASURE.format("Near Weir"), first, last)
    assert (min(hours), max(hours), len(hours)) == (first, last, 25)


def test_hours_the_agency_doubts_or_lacks_are_left_out(agency):
    text = (ea_csv(FIRST, [0.2] * 4) + ea_csv(FIRST + HOUR, [0.2] * 4, "Suspect").split("\n", 1)[1]
            + ea_csv(FIRST + 2 * HOUR, [0.2] * 3).split("\n", 1)[1])
    agency.csv = {"Near Weir": text}
    assert set(leaf_compare.official_hours(MEASURE.format("Near Weir"), FIRST + HOUR,
                                           FIRST + 4 * HOUR)) == {FIRST + HOUR}


# --- The comparison ------------------------------------------------------------------------

def hours_of(*values):
    return {FIRST + (i + 1) * HOUR: value for i, value in enumerate(values)}


def test_totals_ratio_and_hours_only_one_saw():
    result = leaf_compare.compare(hours_of(4, 1, 0, 0, 5), hours_of(1.0, 0.0, 0.4, 0.0, 1.0), 0.28)
    assert (result["tips"], result["official_mm"]) == (10, pytest.approx(2.4))
    assert result["ratio"] == pytest.approx(2.8 / 2.4)
    assert result["implied_mm_per_tip"] == pytest.approx(0.24)
    assert (result["both"], result["only_leaf"], result["only_official"]) == (2, 1, 1)
    assert not result["enough"]


def test_days_are_utc_days_and_an_hour_ending_at_midnight_is_the_day_before():
    leaf = {FIRST: 1, FIRST + HOUR: 2, FIRST + 24 * HOUR: 3}
    result = leaf_compare.compare(leaf, dict.fromkeys(leaf, 1.0), 0.5)
    assert {str(day): (d["hours"], d["leaf_mm"], d["official_mm"])
            for day, d in result["days"].items()} == {
        "2027-01-17": (1, 0.5, 1.0), "2027-01-18": (2, 2.5, 2.0)}
    assert result["day_ratios"] == [0.5, 1.25] and result["leaf_mm"] == 3.0


def test_the_interval_is_the_one_an_independent_calculation_gives():
    dice = np.random.default_rng(1)
    official = dice.uniform(1, 12, 30)
    leaf = official * dice.uniform(0.6, 1.3, 30)
    days = [{"leaf_mm": a, "official_mm": b} for a, b in zip(leaf, official)]
    pick = dice.integers(0, 30, (20_000, 30))
    expected = np.percentile(leaf[pick].sum(1) / official[pick].sum(1), [2.5, 97.5])
    assert leaf_compare.interval(days) == pytest.approx(expected, abs=0.015)
    assert leaf_compare.interval(days[:1]) is None


def test_only_hours_that_both_have_are_compared():
    leaf, official = hours_of(1, 1, 9), hours_of(0.2, 0.4)
    official[FIRST + 9 * HOUR] = 50.0
    result = leaf_compare.compare(leaf, official, 0.2794)
    assert (len(result["hours"]), result["tips"], result["official_mm"]) == (
        2, 2, pytest.approx(0.6))


@pytest.mark.parametrize("days, mm_a_day, enough", [
    (8, 3.2, True), (7, 6.0, False), (8, 3.0, False), (30, 0.8, False), (25, 1.0, True)])
def test_the_rule_for_enough_rain(days, mm_a_day, enough):
    leaf, official = {}, {}
    for day in range(days):
        leaf[FIRST + day * 24 * HOUR + HOUR] = 3
        official[FIRST + day * 24 * HOUR + HOUR] = mm_a_day
    result = leaf_compare.compare(leaf, official, 0.2794)
    assert result["enough"] is enough
    assert leaf_compare.verdict(result).startswith("Too little rain") is not enough


def weather(days, true_mm_per_tip, seed=1, noise=0.15):
    """The same rain at both places but for some noise, as rows of the diary and a gauge's file."""
    dice = random.Random(seed)
    lines, quarters, in_bucket = [], [], 0.0
    for _ in range(days):
        rain = dice.random() < 0.5
        begin, long, rate = dice.randrange(0, 70), dice.randrange(4, 24), dice.uniform(0.1, 0.5)
        here = rate * dice.uniform(1 - noise, 1 + noise)
        for quarter in range(96):
            falls = rain and begin <= quarter < begin + long
            quarters.append(round(round(rate / 0.2 + dice.uniform(-.5, .5)) * 0.2, 1)
                            if falls else 0.0)
            for _ in range(3):
                in_bucket += here / 3 if falls else 0.0
                tips = int(in_bucket / true_mm_per_tip)
                in_bucket -= tips * true_mm_per_tip
                lines.append(tips)
    return diary(lines), ea_csv(FIRST, quarters)


def run(tmp_path, agency, rows, text, say=lambda line: None):
    agency.csv = {"Near Weir": text}
    folder = tmp_path / "private"
    leaf_collect.write_rows(folder / "diary.csv", rows)
    settings = dict(PLACE)
    result = leaf_compare.run(folder, settings, tmp_path / "reports", say=say)
    return folder / "compare", tmp_path / "reports", result


@pytest.mark.parametrize("true, agrees", [(0.2794, True), (0.40, False)])
def test_a_wrong_number_for_the_tip_is_found(tmp_path, agency, true, agrees):
    rows, text = weather(80, true)
    _, _, result = run(tmp_path, agency, rows, text)
    assert result["implied_mm_per_tip"] == pytest.approx(true, rel=0.07)
    low, high = result["ratio_95"]
    assert low < result["ratio"] < high and (low <= 1 <= high) is agrees
    said = leaf_compare.verdict(result)
    assert ("is within what this can tell apart" in said) is agrees
    assert ("before changing the number" in said) is not agrees


def test_a_gauge_that_never_tips_is_said_to_be_broken(tmp_path, agency):
    rows, text = weather(80, 0.2794)
    for r in rows:
        r["tips"] = 0
    _, reports, result = run(tmp_path, agency, rows, text)
    assert "no tip at all" in leaf_compare.verdict(result)


def test_too_little_rain_publishes_nothing(tmp_path, agency):
    rows, text = weather(6, 0.2794)
    said = []
    private, reports, result = run(tmp_path, agency, rows, text, say=said.append)
    assert not reports.exists() and "Too little rain" in said[0]
    assert "So far:" in (private / "report.md").read_text() and (private / "figure.png").exists()


# --- What may be published --------------------------------------------------------------------

@pytest.fixture
def published(tmp_path, agency):
    rows, text = weather(80, 0.2794)
    private, reports, result = run(tmp_path, agency, rows, text)
    (folder,) = reports.iterdir()
    return private, folder, result


def test_the_private_report_names_the_gauge_and_the_public_one_does_not(published):
    private, folder, result = published
    assert "Near Weir" in (private / "report.md").read_text()
    assert folder.name == "january-2027-to-april-2027"
    assert sorted(path.name for path in folder.iterdir()) == ["figure.png", "report.json",
                                                             "report.md"]
    text = (folder / "report.md").read_text() + (folder / "report.json").read_text()
    for word in ("Near", "Weir", "TP", "51.4", "km", "hydrology/id"):
        assert word not in text, word


def test_the_public_report_holds_no_date_and_no_amount_of_the_official_gauge(published):
    _, folder, result = published
    facts = json.loads((folder / "report.json").read_text())
    text = (folder / "report.md").read_text()
    assert not re.search(r"\d{4}-\d\d-\d\d|\b\d{1,2} (Jan|Feb|Mar|Apr)", text)
    assert set(facts) == {
        "months", "about_days_compared", "leaf_rain_about_mm", "mm_per_tip_in_use",
        "leaf_percent_of_official", "interval_95_percent", "rainy_hours_seen_by_both_percent",
        "rainy_hours_only_leaf_percent", "rainy_hours_only_official_percent", "enough_rain_rule"}
    assert facts["leaf_rain_about_mm"] % 10 == facts["about_days_compared"] % 10 == 0
    for amount in (result["official_mm"], result["leaf_mm"]):
        assert f"{amount:.1f}" not in text and f" {amount:.0f} mm" not in text


def test_every_published_number_is_right():
    hours = [{"end": FIRST + (i + 1) * HOUR} for i in range(24 * 44)]
    facts = leaf_compare.public_facts({
        "hours": hours, "leaf_mm": 126.3, "mm_per_tip": 0.2794, "ratio": 0.934,
        "ratio_95": (0.881, 1.017), "both": 60, "only_leaf": 15, "only_official": 25})
    rule = facts.pop("enough_rain_rule")
    assert facts == {
        "months": "January 2027 to March 2027", "about_days_compared": 40,
        "leaf_rain_about_mm": 130, "mm_per_tip_in_use": 0.2794, "leaf_percent_of_official": 93,
        "interval_95_percent": [88, 102], "rainy_hours_seen_by_both_percent": 60,
        "rainy_hours_only_leaf_percent": 15, "rainy_hours_only_official_percent": 25}
    assert "25 mm on 8 days with 1 mm" in rule
    january = leaf_compare.public_facts({
        "hours": hours[:24 * 14], "leaf_mm": 30.0, "mm_per_tip": 0.2794, "ratio": 1.0,
        "ratio_95": (0.9, 1.1), "both": 0, "only_leaf": 0, "only_official": 0})
    assert january["months"] == "January 2027"        # its last hour ends in February


@pytest.mark.parametrize("label", ["Sheltered", "rainy day"])
def test_a_report_that_names_the_gauge_is_refused(tmp_path, published, monkeypatch, label):
    _, _, result = published
    gauge = {"label": label, "reference": "", "measure": "https://x/abc", "km": 2.0}
    monkeypatch.setattr(leaf_compare, "LIMITS", "Sheltered by a wall.")
    with pytest.raises(leaf_compare.PlaceLeak):
        leaf_compare.publish(result, PLACE, gauge, tmp_path / "refused")
    assert [p for p in (tmp_path / "refused").rglob("*") if p.is_file()] == []


@pytest.mark.parametrize("text, leaks", [
    ("one tip is 0.2794 mm, 0.28 mm", False), ("the gauge is 2.9 km away", True),
    ("at 51.4321, -0.2794", True), ("on 17 January", True), ("2027-01-17", True),
    ("January 2027 to April 2027, about 80 days", False), ("station NEAR WEIR", True)])
def test_what_counts_as_giving_the_place_away(text, leaks):
    gauge = {"label": "Near Weir", "reference": "Near Weir-TP", "measure": "https://x/abc"}
    assert bool(leaf_compare.place_leaks(text, PLACE, gauge)) is leaks


# --- The command -------------------------------------------------------------------------------

def test_the_place_is_asked_for_once_and_kept_private(tmp_path, agency, capsys):
    rows, text = weather(20, 0.2794)
    agency.csv = {"Near Weir": text}
    folder = tmp_path / "private"
    leaf_collect.write_rows(folder / "diary.csv", rows)
    more = ["--folder", str(folder), "--reports", str(tmp_path / "reports")]
    with pytest.raises(SystemExit):
        leaf_compare.main(more)
    assert "--lat" in capsys.readouterr().err
    assert leaf_compare.main(["--lat", "51.4321", "--lon", "-0.2794", *more]) == 0
    assert leaf_compare.main(more) == 0
    assert sum(url.endswith("stations.json") for url, _ in agency.asked) == 1
    assert leaf_collect.load_settings(folder)["gauge"]["label"] == "Near Weir"


def test_an_agency_that_does_not_answer_is_said(tmp_path, monkeypatch, capsys):
    def away(*_, **__):
        raise OSError("no internet")

    monkeypatch.setattr(rain_gap, "http_get", away)
    folder = tmp_path / "private"
    leaf_collect.write_rows(folder / "diary.csv", diary([0] * 24))
    assert leaf_compare.main(["--lat", "51.4", "--lon", "-0.2", "--folder", str(folder)]) == 2
    assert "no internet" in capsys.readouterr().out
