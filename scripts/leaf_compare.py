"""Compare the leaf node's rain with the nearest official rain gauge.

    python scripts/leaf_compare.py --lat <latitude> --lon <longitude>   # the first time
    python scripts/leaf_compare.py

The leaf's rain comes from leaf_diary/diary.csv (scripts/leaf_collect.py), the
official rain from the Environment Agency's open hydrology interface, which
scripts/fetch_history.py and scripts/rain_gap.py read too: totals of 15 minutes
from a tipping-bucket gauge, about an hour old. Only clock hours that both
measured from end to end are compared. The result is above all a check of the
rain per tip (0.2794 mm), which is the maker's number and not ours.

Privacy. Where the leaf stands is kept in the git-ignored leaf_diary/ folder
and nowhere else; the Environment Agency is sent it rounded to 0.1 degree
(about 10 km). There are two reports:

  * leaf_diary/compare/ is yours: dates, amounts, and the gauge by name. The
    gauge's numbers are public, so anybody could find the gauge, and with it
    your part of town, from a dated figure alone. Do not publish this one.
  * evidence/leaf-rain/<months>/ may be published: only how the leaf compares
    with the gauge, never the gauge's name, its distance or its amounts, and no
    dates but the months. It is written only when there is enough rain to judge.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import re
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.nodes import haversine_km
from scripts import field_check, leaf_collect, rain_gap
from scripts.fetch_history import GAUGE_URL

FOLDER = leaf_collect.FOLDER                  # private and git-ignored
REPORTS = ROOT / "evidence" / "leaf-rain"     # no location in it
UTC = timezone.utc
HOUR = timedelta(hours=1)
MAKERS_MM_PER_TIP = 0.2794

# Declared on 28 December 2026, before the leaf had stood outside for a day.
ENOUGH_MM = 25.0            # rain at the official gauge
ENOUGH_DAYS = 8             # rainy days: at least RAINY_MM at the official gauge
RAINY_MM = 1.0
WHOLE_HOUR_S = 3540         # an hour counts when the leaf watched at least 59 minutes of it
LONGEST_LINE_S = 900        # tips of a longer stretch cannot be given to an hour
SOUND = "GEU"               # the agency's marks: good, estimated, not yet checked


class PlaceLeak(RuntimeError):
    """The report for publication would have said where the leaf stands."""


# --- The leaf's hours ------------------------------------------------------------------

def leaf_hours(rows: list[dict]) -> tuple[dict, dict]:
    """Tips in each clock hour the leaf watched from end to end, by the hour's end; and what
    could not be used: tips without a time, or of a stretch too long to give to one hour."""
    watched, tips, stuck = defaultdict(float), defaultdict(int), set()
    unused = {"no_time": 0, "long_stretch": 0}
    before = None
    for row in rows:
        end = leaf_collect.when(row)
        follows = (before is not None and before["diary"] == row["diary"]
                   and before["boot"] == row["boot"] and before["line"] + 1 == row["line"])
        start_known = leaf_collect.when(before) if follows else None
        before = row
        if end is None:
            unused["no_time"] += row["tips"]
            continue
        # The first line of a start-up reaches back to power-on, one after lost lines five minutes.
        first_line = 300 if row["uptime_s"] > LONGEST_LINE_S else row["uptime_s"]
        start = start_known or end - timedelta(seconds=first_line)
        if (end - start).total_seconds() > LONGEST_LINE_S and row["tips"]:
            unused["long_stretch"] += row["tips"]
            continue
        middle = start + (end - start) / 2
        tips[hour_end(middle)] += row["tips"]
        at = start
        while at < end:
            close = hour_end(at)
            watched[close] += (min(close, end) - at).total_seconds()
            if row["rain_switch"] != "ok":
                stuck.add(close)
            at = close
    return ({hour: tips[hour] for hour in sorted(watched)
             if watched[hour] >= WHOLE_HOUR_S and hour not in stuck}, unused)


def hour_end(moment: datetime) -> datetime:
    """The end of the clock hour that holds this moment; a full hour begins the next one."""
    return moment.replace(minute=0, second=0, microsecond=0) + HOUR


# --- The official gauge ------------------------------------------------------------------

def stations_near(latitude: float, longitude: float) -> list[dict]:
    """Official 15-minute rain gauges, nearest first. The place is sent rounded to 0.1 degree."""
    _, body = rain_gap.http_get(GAUGE_URL, {
        "observedProperty": "rainfall", "lat": f"{latitude:.1f}", "long": f"{longitude:.1f}",
        "dist": 40, "_limit": 500}, attempts=2, timeout=60)
    found = []
    for item in json.loads(body)["items"]:
        for measure in item.get("measures", []):
            if measure["@id"].endswith("rainfall-t-900-mm-qualified"):
                try:
                    km = haversine_km(latitude, longitude, float(item["lat"]), float(item["long"]))
                except (KeyError, TypeError, ValueError):
                    continue
                found.append({"label": str(item["label"]), "km": round(km, 1),
                              "measure": measure["@id"].replace("http://", "https://"),
                              "reference": str(item.get("stationReference", ""))})
    return sorted(found, key=lambda station: station["km"])


def official_hours(measure: str, first: datetime, last: datetime) -> dict:
    """Rain (mm) in each hour from ``first`` to ``last`` with four sound quarters, by its end."""
    _, body = rain_gap.http_get(measure + "/readings.csv", {
        "mineq-date": (first - HOUR).date().isoformat(),
        "max-date": (last + timedelta(days=1)).date().isoformat(), "_limit": 100000},
        attempts=2, timeout=60)
    hours = int((last - first) / HOUR) + 1
    found = rain_gap.gauge_hours(rain_gap.read_ea_csv(body.decode("utf-8")), first, hours)
    return {first + i * HOUR: mm for i, (mark, mm) in enumerate(zip(found["status"], found["mm"]))
            if mark in SOUND}


def find_gauge(settings: dict, first: datetime, last: datetime) -> tuple[dict, dict]:
    """The nearest gauge that measured at least half of these hours, and its hours."""
    needed = (int((last - first) / HOUR) + 1) / 2
    if settings.get("gauge"):
        return settings["gauge"], official_hours(settings["gauge"]["measure"], first, last)
    for station in stations_near(settings["latitude"], settings["longitude"])[:6]:
        hours = official_hours(station["measure"], first, last)
        if len(hours) >= needed:
            return station, hours
    raise SystemExit("None of the six nearest official gauges measured in this time.")


# --- The comparison ---------------------------------------------------------------------

def compare(leaf: dict, official: dict, mm_per_tip: float) -> dict:
    """The leaf against the gauge over the hours that both have."""
    hours = [{"end": hour, "tips": leaf[hour], "leaf_mm": leaf[hour] * mm_per_tip,
              "official_mm": official[hour]} for hour in sorted(leaf.keys() & official.keys())]
    days: dict = {}
    for hour in hours:
        day = days.setdefault((hour["end"] - HOUR).date(),
                              {"hours": 0, "leaf_mm": 0.0, "official_mm": 0.0})
        day["hours"] += 1
        day["leaf_mm"] += hour["leaf_mm"]
        day["official_mm"] += hour["official_mm"]
    tips = sum(hour["tips"] for hour in hours)
    official_mm = sum(hour["official_mm"] for hour in hours)
    rainy = [day for day in days.values() if day["official_mm"] >= RAINY_MM - 1e-9]
    ratio = tips * mm_per_tip / official_mm if official_mm else None
    both = sum(1 for h in hours if h["tips"] and h["official_mm"])
    result = {
        "hours": hours, "days": days, "tips": tips, "mm_per_tip": mm_per_tip,
        "leaf_mm": tips * mm_per_tip, "official_mm": official_mm, "rainy_days": len(rainy),
        "enough": official_mm >= ENOUGH_MM - 1e-9 and len(rainy) >= ENOUGH_DAYS,
        "ratio": ratio, "ratio_95": interval(list(days.values())),
        "implied_mm_per_tip": official_mm / tips if tips else None,
        "both": both, "only_leaf": sum(1 for h in hours if h["tips"]) - both,
        "only_official": sum(1 for h in hours if h["official_mm"]) - both,
        "day_ratios": sorted(day["leaf_mm"] / day["official_mm"] for day in rainy),
    }
    return result


def interval(days: list[dict], draws: int = 2000) -> tuple[float, float] | None:
    """The middle 95% of the ratio when whole days are drawn again and again with replacement."""
    if sum(1 for day in days if day["official_mm"]) < 2:
        return None
    dice, ratios = random.Random(20270115), []
    while len(ratios) < draws:
        drawn = dice.choices(days, k=len(days))
        official = sum(day["official_mm"] for day in drawn)
        if official:
            ratios.append(sum(day["leaf_mm"] for day in drawn) / official)
    ratios.sort()
    return ratios[int(0.025 * draws)], ratios[int(0.975 * draws)]


def percent(share: float) -> str:
    return f"{100 * share:.0f}%"


def verdict(result: dict) -> str:
    """What the comparison says, in plain words. Holds no amount of the official gauge."""
    if not result["enough"]:
        return ("Too little rain to judge yet: this needs "
                f"{ENOUGH_MM:g} mm on {ENOUGH_DAYS} rainy days at the official gauge. Leave the "
                "leaf outside and run this again later.")
    low, high = result["ratio_95"]
    text = (f"The leaf caught {percent(result['ratio'])} of the official gauge's rain "
            f"(95% interval {percent(low)} to {percent(high)}). ")
    if not result["tips"]:
        return text + "It counted no tip at all: check the gauge's wires and that its bucket rocks."
    same = (f"If it rained the same at both places, one tip is "
            f"{result['implied_mm_per_tip']:.3f} mm")
    if low <= 1 <= high:
        return (text + f"{same}; the {result['mm_per_tip']:g} mm in use is within what this can "
                "tell apart.")
    return (text + f"{same}, not {result['mm_per_tip']:g} mm. A wall, a tree or a roof close by, "
            "a tilted gauge, frost, or really different rain would do the same: pour a known "
            "amount of water through it (docs/leaf_node.md, step 7) before changing the number.")


# --- The two reports -----------------------------------------------------------------------

LIMITS = ("One leaf and one official gauge at another place. The rain at two places differs, most "
          "of all in showers, so this checks the rain per tip only as well as the two places had "
          "the same rain. A bucket keeps up to one tip of water, so light rain can count an hour "
          "late. Snow and frost are not told apart from dry hours.")
SOURCE = ("Official rain: Environment Agency hydrology data, Open Government Licence v3.0 "
          "(contains Environment Agency data), in part not yet checked by the agency.")


def private_report(result: dict, gauge: dict, unused: dict) -> str:
    hours, days = result["hours"], result["days"]
    lines = ["# The leaf's rain against the official gauge (private: do not publish)", "",
             f"Official gauge: {gauge['label']}, {gauge['km']} km away.", "",
             verdict(result), ""]
    if not result["enough"]:
        lines += [f"So far: {result['official_mm']:.1f} mm on {result['rainy_days']} rainy days "
                  f"at the official gauge, {result['leaf_mm']:.1f} mm at the leaf.", ""]
    lines += ["| Over the hours both measured | |", "|---|---|"]
    if hours:
        lines += [f"| From, to (UTC) | {hours[0]['end'] - HOUR:%d %b %Y %H:%M}, "
                  f"{hours[-1]['end']:%d %b %Y %H:%M} |"]
    lines += [f"| Complete hours | {len(hours)} |",
              f"| Leaf | {result['tips']} tips = {result['leaf_mm']:.1f} mm |",
              f"| Official gauge | {result['official_mm']:.1f} mm |",
              f"| Hours in which both saw rain | {result['both']} |",
              f"| Only the leaf | {result['only_leaf']} |",
              f"| Only the official gauge | {result['only_official']} |",
              f"| Tips left out: no time, too long a stretch | {unused['no_time']}, "
              f"{unused['long_stretch']} |", "",
              "| Day (UTC) | hours | leaf mm | official mm |", "|---|---|---|---|"]
    lines += [f"| {day} | {d['hours']} | {d['leaf_mm']:.1f} | {d['official_mm']:.1f} |"
              for day, d in days.items() if d["leaf_mm"] or d["official_mm"]]
    alone = [h for h in hours if abs(h["leaf_mm"] - h["official_mm"]) >= 1
             and not (h["tips"] and h["official_mm"])]
    if alone:
        lines += ["", "Hours in which only one of them saw rain, and at least 1 mm of it:", ""]
        lines += [f"- the hour to {h['end']:%d %b %H:%M}: leaf {h['leaf_mm']:.1f}, official "
                  f"{h['official_mm']:.1f} mm" for h in alone]
    return "\n".join([*lines, "", LIMITS, "", SOURCE, ""])


def public_facts(result: dict) -> dict:
    """All that the published report may be made of: only the leaf relative to the gauge."""
    first, last = result["hours"][0]["end"] - HOUR, result["hours"][-1]["end"] - HOUR
    seen = max(1, result["both"] + result["only_leaf"] + result["only_official"])
    low, high = result["ratio_95"]
    return {
        "months": f"{first:%B %Y}" + ("" if (first.year, first.month) == (last.year, last.month)
                                       else f" to {last:%B %Y}"),
        "about_days_compared": round(len(result["hours"]) / 240) * 10,
        "leaf_rain_about_mm": round(result["leaf_mm"] / 10) * 10,
        "mm_per_tip_in_use": result["mm_per_tip"],
        "leaf_percent_of_official": round(100 * result["ratio"]),
        "interval_95_percent": [round(100 * low), round(100 * high)],
        "rainy_hours_seen_by_both_percent": round(100 * result["both"] / seen),
        "rainy_hours_only_leaf_percent": round(100 * result["only_leaf"] / seen),
        "rainy_hours_only_official_percent": round(100 * result["only_official"] / seen),
        "enough_rain_rule": f"at least {ENOUGH_MM:g} mm on {ENOUGH_DAYS} days with {RAINY_MM:g} mm "
                            "or more at the official gauge, declared before the first day outside",
    }


def public_report(facts: dict, result: dict) -> str:
    return "\n".join([
        "# The leaf's rain against an official gauge", "",
        f"{facts['months']}, about {facts['about_days_compared']} days of whole hours that both "
        f"measured, about {facts['leaf_rain_about_mm']} mm of rain at the leaf.", "",
        verdict(result), "", "![Each rainy day](figure.png)", "",
        "| Hours in which at least one of them saw rain | |", "|---|---|",
        f"| both | {facts['rainy_hours_seen_by_both_percent']}% |",
        f"| only the leaf | {facts['rainy_hours_only_leaf_percent']}% |",
        f"| only the official gauge | {facts['rainy_hours_only_official_percent']}% |", "",
        f"Enough rain to judge means {facts['enough_rain_rule']}.", "", LIMITS, "",
        "The official gauge is not named, and neither its distance nor its amounts nor any date "
        "are given: its numbers are public, so they would tell where the leaf stands.", "",
        SOURCE, ""])


def place_leaks(text: str, settings: dict, gauge: dict) -> list[str]:
    """Every way a text gives the place away: the gauge, a distance, a coordinate or a date."""
    words = [gauge["label"], gauge["reference"], gauge["measure"].rsplit("/", 1)[-1]]
    found = [word for word in words if word and word.lower() in text.lower()]
    found += re.findall(r"\d+(?:\.\d+)? ?km\b|\b\d{4}-\d{2}-\d{2}|\b\d{1,2} [A-Z][a-z]{2,8}\b", text)
    # The rain per tip (0.2794 mm) looks like a longitude in west London.
    others = re.sub(r"\d+\.\d+ mm|mm_per_tip_in_use\D+\d+\.\d+", "", text)
    return found + field_check.location_leaks(others, settings, None)


INK, OFFICIAL, SOFT = "#191919", "#257de0", "#e6e6e6"
STYLE = {"font.size": 9, "axes.edgecolor": "#b0b0b0", "axes.labelcolor": INK,
         "xtick.color": "#666666", "ytick.color": "#666666"}


def private_figure(result: dict):
    """The rain added up, and each day's rain: with dates and amounts."""
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt
    figure, (total, daily) = plt.subplots(2, 1, figsize=(9, 6), sharex=True)
    ends = [h["end"] for h in result["hours"]]
    for name, key, colour in (("Official gauge", "official_mm", OFFICIAL), ("Leaf", "leaf_mm", INK)):
        added, height = [], 0.0
        for hour in result["hours"]:
            height += hour[key]
            added.append(height)
        total.plot(ends, added, color=colour, lw=1.8, label=name)
        shift = timedelta(hours=7 if key == "official_mm" else 17)
        noon = [datetime(d.year, d.month, d.day, tzinfo=UTC) + shift for d in result["days"]]
        daily.bar(noon, [day[key] for day in result["days"].values()], width=0.4, color=colour)
    total.set_ylabel("Rain added up (mm)")
    total.legend(frameon=False, loc="upper left")
    daily.set_ylabel("Rain each day (mm)")
    daily.xaxis.set_major_formatter(mdates.ConciseDateFormatter(mdates.AutoDateLocator()))
    daily.set_xlabel("UTC; only hours that both measured")
    total.set_title("Private: the dates tell which gauge it is", loc="left", fontsize=10)
    return figure


def public_figure(result: dict):
    """One dot for each rainy day, by how much of the official rain the leaf caught."""
    import matplotlib.pyplot as plt
    figure, axis = plt.subplots(figsize=(8, 3.4))
    low, high = result["ratio_95"]
    axis.axvspan(100 * low, 100 * high, color=SOFT, lw=0, label="95% interval of all rain together")
    axis.axvline(100 * result["ratio"], color=INK, lw=1.8, label="All rain together")
    axis.axvline(100, color=OFFICIAL, lw=1.3, ls=(0, (4, 2)), label="As much as the official gauge")
    stacks: dict = defaultdict(int)
    for ratio in result["day_ratios"]:
        place = min(20, round(10 * ratio)) * 10       # steps of 10%; 200% and more together
        stacks[place] += 1
        axis.plot(place, stacks[place], "o", color=INK, ms=6)
    axis.set_xlim(-5, 205)
    axis.set_ylim(0, max([*stacks.values(), 3]) + 1)
    axis.set_yticks([])
    axis.set_ylabel("Rainy days")
    axis.set_xlabel("Rain at the leaf, in % of the official gauge (each dot is one rainy day)")
    axis.legend(frameon=False, loc="upper right", fontsize=8)
    return figure


def save(figure_of, result: dict, folder: Path) -> str:
    """Draw and save figure.png; returns every text in it."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.text import Text
    with matplotlib.rc_context(STYLE):
        figure = figure_of(result)
        for axis in figure.axes:
            axis.spines[["top", "right"]].set_visible(False)
        figure.tight_layout()
        figure.canvas.draw()
        texts = "\n".join(text.get_text() for text in figure.findobj(Text))
        folder.mkdir(parents=True, exist_ok=True)
        figure.savefig(folder / "figure.png", dpi=150, facecolor="white",
                       metadata={"Software": None})
        plt.close(figure)
    return texts


def publish(result: dict, settings: dict, gauge: dict, reports: Path) -> Path:
    """Write the report without a place, or raise PlaceLeak and leave nothing behind."""
    facts = public_facts(result)
    folder = reports / re.sub(r"\W+", "-", facts["months"].lower())
    markdown, record = public_report(facts, result), json.dumps(facts, indent=2) + "\n"
    drawn = save(public_figure, result, folder)
    leaks = place_leaks("\n".join([markdown, record, drawn]), settings, gauge)
    if leaks:
        (folder / "figure.png").unlink()
        raise PlaceLeak(f"the report for publication would give the place away ({len(leaks)} "
                        "times), so it was not written")
    (folder / "report.md").write_text(markdown, encoding="utf-8", newline="\n")
    (folder / "report.json").write_text(record, encoding="utf-8", newline="\n")
    return folder


def run(folder: Path, settings: dict, reports: Path = REPORTS, say=print) -> dict:
    rows = leaf_collect.read_rows(folder / leaf_collect.CSV_NAME)
    leaf, unused = leaf_hours(rows)
    if not leaf:
        raise SystemExit("The diary holds no complete hour with a known time yet: run "
                         "scripts/leaf_collect.py first.")
    gauge, official = find_gauge(settings, min(leaf), max(leaf))
    settings["gauge"] = gauge
    leaf_collect.save_settings(folder, settings)
    result = compare(leaf, official, settings.get("mm_per_tip") or MAKERS_MM_PER_TIP)
    out = folder / "compare"
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.md").write_text(private_report(result, gauge, unused), encoding="utf-8",
                                   newline="\n")
    with open(out / "hours.csv", "w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(["hour_end_utc", "tips", "leaf_mm", "official_mm"])
        writer.writerows([rain_gap.iso_z(h["end"]), h["tips"], f"{h['leaf_mm']:.2f}",
                          h["official_mm"]] for h in result["hours"])
    if result["hours"]:
        save(private_figure, result, out)
    say(verdict(result))
    say(f"{len(result['hours'])} whole hours compared; leaf {result['leaf_mm']:.1f} mm, official "
        f"{result['official_mm']:.1f} mm on {result['rainy_days']} rainy days.")
    say(f"Your report, with dates and the gauge's name, not for publication: {out}")
    if result["enough"]:
        say(f"For publication, without place or dates: {publish(result, settings, gauge, reports)}")
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Compare the leaf's rain with the nearest "
                                                 "official gauge.")
    parser.add_argument("--lat", type=float, help="where the leaf stands (kept in leaf_diary/ only)")
    parser.add_argument("--lon", type=float, help="where the leaf stands (kept in leaf_diary/ only)")
    parser.add_argument("--folder", type=Path, default=FOLDER, help=argparse.SUPPRESS)
    parser.add_argument("--reports", type=Path, default=REPORTS, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    settings = leaf_collect.load_settings(args.folder)
    if args.lat is not None or args.lon is not None:
        if args.lat is None or args.lon is None or not (49 < args.lat < 61 and -9 < args.lon < 3):
            parser.error("give both --lat and --lon, in degrees, in Great Britain")
        settings.update({"latitude": args.lat, "longitude": args.lon})
        settings.pop("gauge", None)
    if "latitude" not in settings:
        parser.error("say once where the leaf stands: --lat 51.5 --lon -0.1 (more digits find the "
                     "right gauge). It is kept in leaf_diary/, which git ignores")
    try:
        run(args.folder, settings, args.reports)
    except (leaf_collect.NotADiary, PlaceLeak, OSError, KeyError, ValueError) as error:
        print(f"No comparison: {type(error).__name__}: {error}")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
