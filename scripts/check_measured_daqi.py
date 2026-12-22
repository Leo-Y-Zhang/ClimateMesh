"""Check the measured UK-index comparison again, without ever writing it.

evidence/replay/measured-daqi.json was made by scripts/measured_daqi.py, which
round-3-lock.json keeps byte for byte. UK-AIR has since withdrawn the yearly
CSVs that script downloads (on 22 December 2026 only 2026's were left), and
without them it writes 0 labelled days over the evidence. Run this instead:

    python scripts/check_measured_daqi.py             # offline: count the committed days again
    python scripts/check_measured_daqi.py --download  # and label every day again from UK-AIR

The offline check takes each day's smog alerts from the committed replays and
recounts every table. --download reads the same hourly measurements from the
RData files UK-AIR publishes for R users, one per site and year (24 MB in all,
kept in data/ukair/). If any file is missing, cut short or lacks an hour of its
year, no day is judged. The daily index and the counting rules are the locked
script's own functions.

Exit code 0 means everything agrees, 1 that something differs or is missing.
"""
from __future__ import annotations

import argparse
import calendar
import gzip
import http.client
import struct
import sys
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scripts import measured_daqi as locked  # noqa: E402
from simulation.replay_io import read_json  # noqa: E402

URL = "https://uk-air.defra.gov.uk/openair/R_data/{code}_{year}.RData"
CACHE = locked.CACHE
COLUMNS = {"O3": "ozone", "NO2": "nitrogen_dioxide", "SO2": "sulphur_dioxide",
           "PM10": "pm10", "PM2.5": "pm2_5"}


class Unusable(Exception):
    """A site-year file that is missing, cut short or not what it should be."""


def missing(code: str, year: int, why: object = "not available"):
    raise Unusable(f"{code}_{year}: {why}")


def read_rdata(data: bytes) -> dict:
    """The objects in an RData file: the parts of R's format that tables of numbers use.

    https://cran.r-project.org/doc/manuals/r-release/R-ints.html#Serialization-Formats
    """
    raw, at, symbols = gzip.decompress(data), 7, []
    if raw[:7] not in (b"RDX2\nX\n", b"RDX3\nX\n"):
        raise ValueError("not an RData file")

    def take(form):
        nonlocal at
        values = struct.unpack_from(">" + form, raw, at)
        at += struct.calcsize(">" + form)
        return values

    def item(flags=None):
        flags = take("i")[0] if flags is None else flags
        kind = flags & 255
        if kind == 254:                                         # NULL
            return None
        if kind == 1:                                           # a name, seen for the first time
            symbols.append(item())
            return symbols[-1]
        if kind == 255:                                         # a name seen before
            return symbols[(flags >> 8) - 1]
        if kind == 2:                                           # linked list, read into a dict
            cells = {}
            while kind == 2:
                if flags & 512:
                    item()
                key = item() if flags & 1024 else None
                cells[key] = item()
                flags = take("i")[0]
                kind = flags & 255
            if kind != 254:
                item(flags)
            return cells
        if kind == 9:                                           # text (length -1: missing)
            length = take("i")[0]
            return None if length < 0 else take(f"{length}s")[0]
        if kind == 238:                                         # wrapped vector: the values are in its state
            _, state, _ = item(), item(), item()
            return next(iter(state.values())) if isinstance(state, dict) else state
        if kind in (10, 13, 14):                                # logical, integer, real
            values = take(f"{take('i')[0]}{'d' if kind == 14 else 'i'}")
        elif kind in (16, 19):                                  # text vector, list
            values = [item() for _ in range(take("i")[0])]
        else:
            raise ValueError(f"R type {kind} is not read here")
        return values, (item() if flags & 512 else {})

    if take("3i")[0] == 3:                                      # version 3 names its text encoding
        take(f"{take('i')[0]}s")
    return item()


def parse(data: bytes, code: str, year: int) -> dict:
    """One site-year as the locked script holds it: {date: {pollutant: [24 hourly means]}}."""
    try:
        values, attributes = read_rdata(data)[f"{code}_{year}".encode()]
        table = {name.decode(): column[0] for name, column in zip(attributes[b"names"][0], values)}
        hours = table["date"]
    except (OSError, EOFError, ValueError, KeyError, TypeError, struct.error) as exc:
        missing(code, year, f"unreadable ({type(exc).__name__}: {exc})")
    first = datetime(year, 1, 1, tzinfo=timezone.utc)
    expected = 24 * (366 if calendar.isleap(year) else 365)
    if list(hours) != [first.timestamp() + 3600 * i for i in range(expected)]:
        missing(code, year, f"{len(hours)} hours, not every one of the year's {expected}")
    days = {}
    for name, pollutant in COLUMNS.items():
        # R stamps the start of the hour the old CSVs stamped at its end, so row 0 is slot 0 in both.
        column = [None if v != v else v for v in table.get(name, ())]
        for i in range(0, len(column), 24):
            days.setdefault(first.date() + timedelta(days=i // 24), {})[pollutant] = column[i:i + 24]
    return {"days": days}


def load(code: str, year: int) -> dict:
    """A parsed site-year, from data/ukair/ or UK-AIR. Only a file that passed parse() is kept."""
    path = CACHE / f"{code}_{year}.RData"
    if path.exists():
        return parse(path.read_bytes(), code, year)
    request = urllib.request.Request(URL.format(code=code, year=year),
                                     headers={"User-Agent": "climate-mesh-replay/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            data = response.read()
    except (OSError, http.client.HTTPException) as exc:
        missing(code, year, exc)
    parsed = parse(data, code, year)
    CACHE.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return parsed


def recount(evidence: dict) -> list[str]:
    """Every replayed day, alert count and table that the evidence does not give back."""
    wrong = []
    rows = {(d["event"], d["date"]): d for d in evidence["days"]}
    replayed = {(event, day): model for event in locked.EVENTS for day, model in locked.replay_days(event).items()}
    for key in sorted(rows.keys() | replayed.keys()):
        row, model = rows.get(key), replayed.get(key)
        if row is None or model is None:
            wrong.append(f"{key[1]}: only in the {'evidence' if row else 'replays'}")
        elif not row["sites"] or row["measured"]["all_sites"] != max(s["index"] for s in row["sites"].values()):
            wrong.append(f"{key[1]}: no measured label, or not the highest site index")
        elif any(row[name] != value for name, value in model.items()):
            wrong.append(f"{key[1]}: smog alerts or model input differ from the committed replay")
    for subset, by_threshold in evidence["confusion"].items():
        chosen = [d for d in evidence["days"] if d["set"] == subset]
        for name, threshold in locked.THRESHOLDS.items():
            for label in ("all_sites", "background"):
                for stage in ("round_2", "round_3"):
                    count = locked.confusion(chosen, label, stage, threshold)
                    print(f"{subset:12} {name:18} {label:10} {stage}  days {count['days']}  labelled "
                          f"{count['measured_at_or_above']:2}  hits {count['hits']:2}  misses "
                          f"{count['misses']:2}  false alarms {count['false_alarms']:2}")
                    if count != by_threshold[name][label][stage]:
                        wrong.append(f"{subset} {name} {label} {stage}: the committed table differs")
    alerted = [(d["measured"]["all_sites"] or 0, d["smog_alert_node_hours"]["round_3"] > 0) for d in evidence["days"]]
    high = [hit for index, hit in alerted if index >= 7]
    moderate = [hit for index, hit in alerted if 4 <= index <= 6]
    print(f"Round 3 caught {sum(high)} of {len(high)} High days and {sum(moderate)} of {len(moderate)} Moderate days.")
    return wrong


def relabel(evidence: dict) -> list[str]:
    """Every committed day label that UK-AIR's current files do not give, or the files that are missing."""
    parsed, absent = {}, []
    years = sorted({int(d["date"][:4]) for d in evidence["days"]})
    for code in locked.SITES:
        for year in years:
            try:
                parsed[code, year] = load(code, year)
            except Unusable as exc:
                absent.append(str(exc))
    if absent:
        return [*absent, f"{len(absent)} of {len(locked.SITES) * len(years)} files missing or incomplete: no day judged"]
    background = {c for c, (_, kind) in locked.SITES.items() if "Background" in kind}
    wrong, same_sites, sites = [], 0, 0
    for day in evidence["days"]:
        when = date.fromisoformat(day["date"])
        now = {c: r["index"] for c in locked.SITES if (r := locked.site_day_index(parsed[c, when.year], when))}
        before = {c: site["index"] for c, site in day["sites"].items()}
        for code in sorted(now.keys() | before.keys()):
            sites += 1
            same_sites += now.get(code) == before.get(code)
            if now.get(code) != before.get(code):
                print(f"{day['date']} {code}: site index {before.get(code)} in the evidence, {now.get(code)} now")
        measured = {"all_sites": max(now.values(), default=None),
                    "background": max((i for c, i in now.items() if c in background), default=None)}
        if measured != day["measured"]:
            wrong.append(f"{day['date']}: labelled {day['measured']} in the evidence, {measured} now")
    print(f"UK-AIR today: {len(evidence['days']) - len(wrong)} of {len(evidence['days'])} labelled days agree, "
          f"{same_sites} of {sites} site-days.")
    return wrong


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--download", action="store_true", help="label every day again from UK-AIR's RData files")
    args = parser.parse_args(argv)
    evidence = read_json(locked.OUT)
    wrong = recount(evidence)
    if args.download:
        wrong += relabel(evidence)
    for line in wrong:
        print(f"PROBLEM  {line}")
    print("RESULT: " + ("does not agree" if wrong else "agrees") + " with the committed evidence. Nothing was written to it.")
    return 1 if wrong else 0


if __name__ == "__main__":
    raise SystemExit(main())
