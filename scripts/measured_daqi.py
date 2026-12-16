"""Compare Climate Mesh smog alerts with London's measured UK DAQI, day by day.

Independent labels come from Defra's Automatic Urban and Rural Network (AURN):
hourly measurements published on UK-AIR as one CSV per site and year, e.g.
https://uk-air.defra.gov.uk/datastore/data_files/site_data/CLL2_2024.csv
(Open Government Licence v3.0; contains public sector information licensed
under the OGL, Crown copyright, Defra via uk-air.defra.gov.uk).

Each site-day gets Defra's retrospective daily index (sensors/daqi.py
``daily_index``: daily PM means, the day's highest hourly NO2 and SO2, the
day's highest running 8-hour ozone mean; integers compared after one round).
London's measured index for a day is the highest site index (Defra: the index
for a site or region is set by the highest pollutant concentration), over all
sites and, separately, over background sites only.

A day counts as a Climate Mesh smog alert day when any of the 20 nodes
delivered a smog alert in any replayed hour of that date. The fixture hours
and UK-AIR's GMT hours share date labels (see fixture timing in
docs/replay_report.md), so both sides use the same days. Development days
(2021-2024 windows) and the predeclared 2025 test days are reported apart.

    python scripts/measured_daqi.py            # downloads missing CSVs to data/ukair/
    python scripts/measured_daqi.py --offline  # uses only cached CSVs

The CSVs stay out of git (about 1-6 MB each); their SHA-256 digests and
UK-AIR's own supply dates are recorded in the summary so a rerun can tell
whether Defra has since re-issued (for example ratified) the data.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scripts.fetch_history import EVENTS  # noqa: E402
from sensors import daqi  # noqa: E402
from sensors.history_adapter import daqi_by_node  # noqa: E402
from simulation.replay import ROOT  # noqa: E402
from simulation.replay_io import read_json, write_json  # noqa: E402

URL = "https://uk-air.defra.gov.uk/datastore/data_files/site_data/{code}_{year}.csv"
CACHE = ROOT / "data" / "ukair"
OUT = ROOT / "evidence" / "replay" / "measured-daqi.json"
TEST_PREFIX = "holdout-2025-"
# London AURN sites open across 2021-2025, chosen for coverage of the
# illustrative node area and of all five DAQI pollutants between them.
# Types are UK-AIR's environment types (Urban Traffic = roadside/kerbside).
SITES = {
    "CLL2": ("London Bloomsbury", "Urban Background"),
    "KC1": ("London N. Kensington", "Urban Background"),
    "HORS": ("London Westminster", "Urban Background"),
    "HG4": ("London Haringey Priory Park South", "Urban Background"),
    "HP1": ("London Honor Oak Park", "Urban Background"),
    "TED2": ("London Teddington Bushy Park", "Urban Background"),
    "BEX": ("London Bexley", "Suburban Background"),
    "MY1": ("London Marylebone Road", "Urban Traffic"),
    "CA1": ("Camden Kerbside", "Urban Traffic"),
    "SK5": ("Southwark A2 Old Kent Road", "Urban Traffic"),
}
COLUMNS = {"Ozone": "ozone", "Nitrogen dioxide": "nitrogen_dioxide",
           "Sulphur dioxide": "sulphur_dioxide",
           "PM10 particulate matter (Hourly measured)": "pm10",
           "PM2.5 particulate matter (Hourly measured)": "pm2_5"}
STAGES = {"round_2": ROOT / "evidence" / "replay" / "round-2",
          "round_3": ROOT / "evidence" / "replay"}
LICENCE = ("Open Government Licence v3.0. Contains public sector information licensed under "
           "the Open Government Licence v3.0: Crown copyright, Defra, via uk-air.defra.gov.uk.")


def parse_site_csv(text: str) -> dict:
    """UK-AIR site CSV -> {date: {pollutant: [24 hourly means, hour ending 01:00..24:00 GMT]}}.

    Also returns the supply line, the unit labels and the data statuses seen.
    Blank values are None; nothing is filled in.
    """
    rows = list(csv.reader(io.StringIO(text)))
    header_at = next(i for i, r in enumerate(rows) if r[:2] == ["Date", "time"])
    header = [h.replace("<sub>", "").replace("</sub>", "") for h in rows[header_at]]
    columns = {COLUMNS[name]: j for j, name in enumerate(header) if name in COLUMNS}
    days, units, statuses = {}, Counter(), Counter()
    for row in rows[header_at + 1:]:
        if len(row) < 2 or not row[0].strip():
            continue
        day = date(int(row[0][6:10]), int(row[0][3:5]), int(row[0][0:2]))
        slot = int(row[1][:2]) - 1             # "01:00" -> 0 ... "24:00" -> 23
        arrays = days.setdefault(day, {p: [None] * 24 for p in columns})
        for pollutant, j in columns.items():
            value = row[j].strip() if j < len(row) else ""
            if value:
                arrays[pollutant][slot] = float(value)
                units[f"{pollutant} {row[j + 2]}"] += 1
                statuses[row[j + 1]] += 1
    supplied = rows[0][0].strip() if rows and rows[0] else ""
    return {"days": days, "supplied": supplied, "units": dict(sorted(units.items())),
            "statuses": dict(sorted(statuses.items()))}


def site_day_index(parsed: dict, day: date) -> dict | None:
    """Defra's retrospective daily index for one site and GMT day (None: no data)."""
    today = parsed["days"].get(day)
    if today is None:
        return None
    before = parsed["days"].get(day - timedelta(days=1))
    previous = {p: values[-7:] for p, values in before.items()} if before else None
    result = daqi.daily_index(today, previous)
    if result["index"] is None:
        return None
    top = [p for p, i in result["pollutants"].items() if i == result["index"]]
    return {"index": result["index"], "pollutants": result["pollutants"], "driver": sorted(top)}


# Primary label (the task's): Moderate or worse. Secondary: High or worse, the
# band at which the DAQI alone reaches WARNING in Climate Mesh. Both were fixed
# before any 2025 data were fetched.
THRESHOLDS = {"moderate_or_worse": 4, "high_or_worse": 7}


def confusion(days: list[dict], label: str, stage: str, threshold: int = 4) -> dict:
    """Per-day contingency of alert days against measured days at or above ``threshold``."""
    usable = [d for d in days if d["measured"][label] is not None and stage in d["smog_alert_node_hours"]]
    tp = sum(d["measured"][label] >= threshold and d["smog_alert_node_hours"][stage] > 0 for d in usable)
    fn = sum(d["measured"][label] >= threshold and d["smog_alert_node_hours"][stage] == 0 for d in usable)
    fp = sum(d["measured"][label] < threshold and d["smog_alert_node_hours"][stage] > 0 for d in usable)
    tn = sum(d["measured"][label] < threshold and d["smog_alert_node_hours"][stage] == 0 for d in usable)

    def ratio(a, b):
        return round(a / b, 4) if b else None
    return {"days": len(usable), "excluded_days_without_measurements": len(days) - len(usable),
            "measured_at_or_above": tp + fn, "alert_days": tp + fp,
            "hits": tp, "misses": fn, "false_alarms": fp, "correct_quiet": tn,
            "hit_rate": ratio(tp, tp + fn),            # share of labelled days alerted
            "false_alarm_ratio": ratio(fp, tp + fp),   # share of alert days below the label
            "false_alarm_rate": ratio(fp, fp + tn)}    # share of below-label days alerted


def fetch(code: str, year: int, offline: bool) -> bytes | None:
    path = CACHE / f"{code}_{year}.csv"
    if path.exists():
        return path.read_bytes()
    if offline:
        raise SystemExit(f"missing cached {path.name}; rerun without --offline")
    request = urllib.request.Request(URL.format(code=code, year=year),
                                     headers={"User-Agent": "climate-mesh-replay/1.0"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                data = response.read()
            break
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            if attempt == 2:
                raise
        except (urllib.error.URLError, TimeoutError):
            if attempt == 2:
                raise
        time.sleep(5)
    CACHE.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data


def replay_days(event: str) -> dict:
    """Per date: smog alert node-hours by stage, and the highest DAQI fed to any node."""
    fixture = read_json(ROOT / "data" / "history" / f"{event}.json")
    index = daqi_by_node(fixture)
    out = {}
    for i, hour in enumerate(fixture["hours"]):
        entry = out.setdefault(hour[:10], {"model_input_max_daqi": 0, "smog_alert_node_hours": {}})
        entry["model_input_max_daqi"] = max([entry["model_input_max_daqi"]] +
                                            [v[i] for v in index.values() if v[i] is not None])
    for stage, directory in STAGES.items():
        path = directory / f"{event}-grid.json"
        if not path.exists() and not Path(str(path) + ".gz").exists():
            continue
        for step in read_json(path)["per_hour"]:
            counts = out[step["hour"][:10]]["smog_alert_node_hours"]
            counts[stage] = counts.get(stage, 0) + sum(r["alert"] == "smog" for r in step["nodes"])
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    per_event = {event: replay_days(event) for event in EVENTS
                 if (ROOT / "data" / "history" / f"{event}.json").exists()}
    years = sorted({int(day[:4]) for days in per_event.values() for day in days})
    sources, parsed = {}, {}
    for code in SITES:
        for year in years:
            data = fetch(code, year, args.offline)
            if data is None:
                sources[f"{code}_{year}"] = {"url": URL.format(code=code, year=year), "available": False}
                continue
            parsed[(code, year)] = parse_site_csv(data.decode("utf-8", errors="replace"))
            sources[f"{code}_{year}"] = {
                "url": URL.format(code=code, year=year), "available": True,
                "sha256": hashlib.sha256(data).hexdigest(), "supplied": parsed[(code, year)]["supplied"],
                "units": parsed[(code, year)]["units"], "statuses": parsed[(code, year)]["statuses"]}
    background = [c for c, (_, kind) in SITES.items() if "Background" in kind]
    days = []
    for event, by_day in per_event.items():
        for day, model in sorted(by_day.items()):
            when = date.fromisoformat(day)
            sites = {}
            for code in SITES:
                result = site_day_index(parsed[(code, when.year)], when) if (code, when.year) in parsed else None
                if result is not None:
                    sites[code] = result
            measured = {"all_sites": max((s["index"] for s in sites.values()), default=None),
                        "background": max((sites[c]["index"] for c in background if c in sites),
                                          default=None)}
            days.append({"date": day, "event": event,
                         "set": "test_2025" if event.startswith(TEST_PREFIX) else "development",
                         "measured": measured, "sites": sites, **model})
    table = {}
    for subset in ("development", "test_2025"):
        chosen = [d for d in days if d["set"] == subset]
        if not chosen:
            continue
        table[subset] = {}
        for name, threshold in THRESHOLDS.items():
            table[subset][name] = {label: {stage: confusion(chosen, label, stage, threshold)
                                           for stage in ("round_2", "round_3")}
                                   for label in ("all_sites", "background")}
            # What the model's own air-quality input said, before any alert logic.
            as_alerts = [{**d, "smog_alert_node_hours": {
                "input": int(d["model_input_max_daqi"] >= threshold)}} for d in chosen]
            for label in ("all_sites", "background"):
                table[subset][name][label]["model_input_daqi"] = confusion(
                    as_alerts, label, "input", threshold)
    summary = {
        "method": __doc__.split("\n\n    python")[0],
        "rules": "sensors/daqi.py daily_index; SO2 uses the highest hourly mean (UK-AIR CSVs "
                 "carry hourly means, not Defra's 15-minute mean); PM daily means need 18 of 24 "
                 "hours, 8-hour ozone means 6 of 8 (Defra 2013, 75 % capture).",
        "licence": LICENCE,
        "sites": {code: {"name": name, "environment_type": kind,
                         "info": f"https://uk-air.defra.gov.uk/networks/site-info?site_id={code}"}
                  for code, (name, kind) in SITES.items()},
        "sources": sources, "days": days, "confusion": table,
        "caveats": [
            "Point monitors versus an 11 km modelled grid (CAMS via Open-Meteo): roadside sites "
            "see street-level NO2 and PM that no grid cell resolves.",
            "The 20 nodes are illustrative landmarks, not monitor locations; a London day label "
            "is the highest of up to ten sites, a stricter test than any single node.",
            "Climate Mesh scores a running current-hour index (24-hour PM means), while measured "
            "days use Defra's retrospective daily means, as Defra requires for retrospective use.",
            "Hit and false-alarm rates rest on few Moderate days; they describe these windows only.",
        ],
    }
    write_json(summary, OUT)
    for subset, thresholds in table.items():
        for name, labels in thresholds.items():
            for label, stages in labels.items():
                for stage, c in stages.items():
                    print(f"{subset:12} {name:18} {label:10} {stage:17} days {c['days']:3}  labelled "
                          f"{c['measured_at_or_above']:3}  alert days {c['alert_days']:3}  hits "
                          f"{c['hits']:3}  misses {c['misses']:3}  false alarms {c['false_alarms']:3}  "
                          f"hit rate {c['hit_rate']}  false-alarm ratio {c['false_alarm_ratio']}  "
                          f"false-alarm rate {c['false_alarm_rate']}")
    print(f"Wrote {OUT.relative_to(ROOT)} ({len(days)} days, {len(parsed)} site-year files)")


if __name__ == "__main__":
    main()
