"""Outdoor check of the one physical sensor (the "field check").

On the Raspberry Pi, with the Vernier GDX-WTHR on USB:

    python scripts/field_check.py log --days 5   # start, or resume after a stop
    python scripts/field_check.py status         # how far it has got
    python scripts/field_check.py stop           # or Ctrl-C; `log` resumes it

`log` runs the engine (`run.py --mode hardware`) and copies every hardware
reading into field_check/readings.csv: the engine's own database keeps only the
last 30 minutes. Afterwards, on any computer with internet:

    python scripts/field_check.py analyse --lat <latitude> --lon <longitude>

compares the sensor, hour by hour, with the nearest official airport weather
station (measured: METAR reports from the Iowa Environmental Mesonet archive)
and with Open-Meteo for the sensor's location (modelled), and writes
report.md, report.json and figure.png under evidence/field-check/.

Privacy: the site's coordinates live only on the command line or in the
git-ignored field_check/ folder (site.json). A report never contains a
coordinate, a place name or the station's name, only the distance to the
station in whole kilometres; a report that would is refused. Open-Meteo is sent
the coordinates rounded to 0.01 degree. See docs/field_check.md.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import os
import re
import signal
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

ROOT = Path(__file__).resolve().parent.parent
FOLDER = ROOT / "field_check"                 # private and git-ignored
REPORTS = ROOT / "evidence" / "field-check"   # shareable: no location in it

CSV_FIELDS = ("timestamp_utc", "temperature_c", "relative_humidity_pct", "pressure_hpa",
              "wind_speed_ms")
CHANNELS = ("temperature", "humidity", "pressure", "wind")
LABELS = {"temperature": ("Temperature", "°C"), "humidity": ("Relative humidity", "%RH"),
          "pressure": ("Pressure at sea level", "hPa"), "wind": ("Wind speed", "m/s")}
# Gross-error limits: values outside them are physically implausible here (or
# outside the GDX-WTHR's 0-30 m/s range) and are dropped, and counted.
PLAUSIBLE = {"temperature": (-40.0, 50.0), "humidity": (0.0, 100.0),
             "pressure": (870.0, 1090.0), "wind": (0.0, 30.0)}

# An hourly mean needs data in 45 of its 60 minutes: the 75 % rule for hourly
# values in Directive 2008/50/EC, Annex VII. Fewer than a day of matched hours
# gives no verdict.
MIN_MINUTES = 45
MIN_HOURS = 24

# Declared before any field data exists; the reasons are in docs/field_check.md.
# Temperature: WMO-No. 8 Annex 1.B lets a class 3 site (more than 10 m from
# buildings) add up to 1 degC, plus whole-degree METAR rounding and distance.
# Humidity: the same siting allowance is about 6 %RH at UK humidities; good
# amateur stations stay within 4 %RH (Bell et al. 2015). Pressure: the sensor
# claims 0.2 hPa and pressure barely changes over a few km. Wind at 1.5 m is
# WMO class 4 or 5 (siting effect above 50 % or undefined), so only whether it
# rises and falls with the station is judged.
TARGETS = {
    "temperature": {"bias": 1.0, "rmse": 1.5},
    "humidity": {"bias": 5.0, "rmse": 8.0},
    "pressure": {"bias": 1.0, "rmse": 1.5},
    "wind": {"r": 0.6},
}

# Official airport stations with half-hourly METARs: name, latitude, longitude,
# from the IEM GB__ASOS network table. Never written into a report.
STATIONS = {
    "EGLC": ("London City", 51.5053, 0.0553),
    "EGLL": ("Heathrow", 51.4785, -0.4614),
    "EGWU": ("Northolt", 51.5522, -0.4175),
    "EGKB": ("Biggin Hill", 51.3290, 0.0322),
    "EGKK": ("Gatwick", 51.1481, -0.1903),
    "EGSS": ("Stansted", 51.8812, 0.2232),
    "EGGW": ("Luton", 51.8747, -0.3683),
    "EGLF": ("Farnborough", 51.2800, -0.7727),
}
IEM_URL = "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py"
MODEL_URL = "https://historical-forecast-api.open-meteo.com/v1/forecast"
MODEL_HOURLY = "temperature_2m,relative_humidity_2m,pressure_msl,wind_speed_10m"
USER_AGENT = "climate-mesh-field-check"

KNOT = 1852 / 3600                               # m/s, exactly
WIND_UNITS = {"m/s": 1.0, "km/h": 1 / 3.6, "kn": KNOT, "mp/h": 0.44704, "mph": 0.44704}
QNH = re.compile(r"(?:^|\s)Q(\d{4})(?=\s|$)")

STATE, READINGS, ENGINE_DB, ENGINE_LOG = "state.json", "readings.csv", "engine.db", "engine.log"


class LocationLeak(RuntimeError):
    """A report would have named the site or the station; nothing was written."""


# --- Matching hours ------------------------------------------------------------

def hour_of(moment: datetime) -> datetime:
    """The UTC hour H whose centred window, H-30 min <= t < H+30 min, holds the moment."""
    moment = moment.astimezone(timezone.utc)
    return (moment + timedelta(minutes=30)).replace(minute=0, second=0, microsecond=0)


def _number(text) -> float | None:
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def sensor_hourly(readings) -> tuple[dict, dict]:
    """Hourly sensor means and counts. A channel's mean for hour H uses its
    plausible readings in the centred window and is kept only if they fall in
    at least MIN_MINUTES different minutes."""
    sums = defaultdict(lambda: dict.fromkeys(CHANNELS, 0.0))
    numbers = defaultdict(lambda: dict.fromkeys(CHANNELS, 0))
    minutes = defaultdict(lambda: {channel: set() for channel in CHANNELS})
    total, rejected = 0, dict.fromkeys(CHANNELS, 0)
    for reading in readings:
        total += 1
        moment = reading["time"].astimezone(timezone.utc)
        hour, minute = hour_of(moment), moment.replace(second=0, microsecond=0)
        for channel in CHANNELS:
            value = reading.get(channel)
            if value is None:
                continue
            low, high = PLAUSIBLE[channel]
            if not low <= value <= high:
                rejected[channel] += 1
                continue
            sums[hour][channel] += value
            numbers[hour][channel] += 1
            minutes[hour][channel].add(minute)
    hours = {}
    for hour in sorted(sums):
        row = {channel: sums[hour][channel] / numbers[hour][channel] for channel in CHANNELS
               if len(minutes[hour][channel]) >= MIN_MINUTES}
        if row:
            hours[hour] = row
    return hours, {"readings": total, "rejected": rejected}


def station_hourly(reports) -> dict:
    """Mean of the station's reports in each centred hour (usually those at :50 and :20)."""
    groups = defaultdict(lambda: defaultdict(list))
    for report in reports:
        hour = hour_of(report["time"])
        for channel in CHANNELS:
            if report.get(channel) is not None:
                groups[hour][channel].append(report[channel])
    return {hour: {channel: sum(values) / len(values) for channel, values in by_channel.items()}
            for hour, by_channel in sorted(groups.items())}


def compare(sensor_hours: dict, reference_hours: dict, channel: str) -> dict:
    """Metrics over the hours where both sides have a value; nothing is filled in."""
    pairs = [(sensor_hours[hour][channel], reference_hours[hour][channel])
             for hour in sorted(sensor_hours.keys() & reference_hours.keys())
             if sensor_hours[hour].get(channel) is not None
             and reference_hours[hour].get(channel) is not None]
    return metrics(pairs)


def metrics(pairs) -> dict:
    """n, bias (mean of sensor minus reference), MAE, RMSE and Pearson r."""
    n = len(pairs)
    if not n:
        return dict.fromkeys(("bias", "mae", "rmse", "r", "sensor_mean", "reference_mean"),
                             None) | {"n": 0}
    differences = [s - r for s, r in pairs]
    sensor_mean = sum(s for s, _ in pairs) / n
    reference_mean = sum(r for _, r in pairs) / n
    sxx = sum((s - sensor_mean) ** 2 for s, _ in pairs)
    syy = sum((r - reference_mean) ** 2 for _, r in pairs)
    sxy = sum((s - sensor_mean) * (r - reference_mean) for s, r in pairs)
    # A flat series (a stuck sensor) has no correlation rather than a made-up one.
    r = max(-1.0, min(1.0, sxy / math.sqrt(sxx * syy))) if n >= 3 and sxx > 0 and syy > 0 else None
    return {"n": n, "bias": sum(differences) / n,
            "mae": sum(abs(d) for d in differences) / n,
            "rmse": math.sqrt(sum(d * d for d in differences) / n), "r": r,
            "sensor_mean": sensor_mean, "reference_mean": reference_mean}


# --- Unit conversions ----------------------------------------------------------------

def f_to_c(fahrenheit: float) -> float:
    return (fahrenheit - 32.0) * 5.0 / 9.0


def knots_to_ms(knots: float) -> float:
    return knots * KNOT


def relative_humidity(temperature: float, dew_point: float) -> float:
    """%RH from air and dew-point temperature in degC, over water as WMO reports it:
    e_w(t) = 6.112 exp(17.62 t / (243.12 + t)) hPa (WMO-No. 8, Annex 4.B; the same
    Magnus constants the GDX-WTHR uses for its dew point)."""
    def vapour(t: float) -> float:
        return 6.112 * math.exp(17.62 * t / (243.12 + t))
    return 100.0 * vapour(dew_point) / vapour(temperature)


def sea_level_pressure(station_hpa: float, height_m: float) -> float:
    """Station pressure reduced to sea level with the standard atmosphere: the
    formula the GDX-WTHR uses for its barometric channel (Vernier manual), which
    is also how QNH is defined."""
    return station_hpa / (1.0 - height_m / 44330.0) ** 5.255


def qnh_from_metar(text: str | None) -> float | None:
    """QNH from a METAR, centred. METARs round QNH down to the whole hPa
    (Regulation (EU) 2017/373, Annex V, MET.TR.205), so the true value lies
    between Q and Q + 1: adding 0.5 removes the -0.5 hPa average bias."""
    match = QNH.search(text or "")
    return int(match[1]) + 0.5 if match else None


# --- Reading the three sources ------------------------------------------------------

def read_sensor_csv(path):
    """Readings kept by `log`, in time order, skipping damaged or repeated lines."""
    previous = None
    with open(path, newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            try:
                moment = datetime.fromisoformat(row["timestamp_utc"])
            except (KeyError, TypeError, ValueError):
                continue
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
            if previous is not None and moment <= previous:
                continue
            previous = moment
            yield {"time": moment, "temperature": _number(row.get("temperature_c")),
                   "humidity": _number(row.get("relative_humidity_pct")),
                   "pressure": _number(row.get("pressure_hpa")),
                   "wind": _number(row.get("wind_speed_ms"))}


def parse_metar_csv(text: str) -> list[dict]:
    """Reports from an IEM ASOS/METAR CSV (station, valid, tmpf, dwpf, sknt, metar).

    IEM serves the METAR's whole-degree Celsius values converted to Fahrenheit;
    converting back and rounding to 0.1 recovers them exactly."""
    by_time = {}
    for row in csv.DictReader(io.StringIO(text)):
        try:
            moment = datetime.strptime(row["valid"], "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
        except (KeyError, TypeError, ValueError):
            continue
        fahrenheit, dew_fahrenheit, knots = (_number(row.get(key))
                                             for key in ("tmpf", "dwpf", "sknt"))
        temperature = None if fahrenheit is None else round(f_to_c(fahrenheit), 1)
        dew_point = None if dew_fahrenheit is None else round(f_to_c(dew_fahrenheit), 1)
        humidity = (relative_humidity(temperature, dew_point)
                    if temperature is not None and dew_point is not None else None)
        by_time[moment] = {"time": moment, "temperature": temperature, "humidity": humidity,
                           "pressure": qnh_from_metar(row.get("metar")),
                           "wind": None if knots is None else knots_to_ms(knots)}
    return [by_time[moment] for moment in sorted(by_time)]


def parse_open_meteo(payload: dict) -> dict:
    """Hourly modelled values keyed by UTC hour (Open-Meteo values are instants)."""
    hourly, units = payload["hourly"], payload.get("hourly_units", {})
    unit = units.get("wind_speed_10m", "m/s")
    if unit not in WIND_UNITS:
        raise ValueError(f"unexpected Open-Meteo wind unit {unit!r}")
    offset = timedelta(seconds=payload.get("utc_offset_seconds", 0))
    names = {"temperature": "temperature_2m", "humidity": "relative_humidity_2m",
             "pressure": "pressure_msl", "wind": "wind_speed_10m"}
    hours = {}
    for i, stamp in enumerate(hourly["time"]):
        hour = (datetime.fromisoformat(stamp) - offset).replace(tzinfo=timezone.utc)
        row = {channel: hourly[name][i] for channel, name in names.items()}
        if row["wind"] is not None:
            row["wind"] *= WIND_UNITS[unit]
        hours[hour] = row
    return hours


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 2 * 6371.0088 * math.asin(math.sqrt(a))


def nearest_station(latitude: float, longitude: float,
                    station: str | None = None) -> tuple[str, int]:
    """The nearest built-in station (or the one asked for) and its distance in whole km."""
    codes = [station] if station else list(STATIONS)
    code = min(codes, key=lambda c: distance_km(latitude, longitude, *STATIONS[c][1:]))
    return code, int(distance_km(latitude, longitude, *STATIONS[code][1:]) + 0.5)


def _download(url: str, params) -> str:
    request = urllib.request.Request(f"{url}?{urllib.parse.urlencode(params)}",
                                     headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.read().decode("utf-8")
    except (urllib.error.URLError, TimeoutError, OSError, UnicodeDecodeError) as error:
        raise SystemExit(f"Download failed ({error}). Check the internet connection, "
                         "or rerun with --offline to reuse the last downloads.") from error


def metar_params(code: str, first: datetime, last: datetime) -> list[tuple[str, str]]:
    stamp = "%Y-%m-%dT%H:%M:%SZ"
    return [("station", code), ("data", "tmpf"), ("data", "dwpf"), ("data", "sknt"),
            ("data", "metar"), ("sts", (first - timedelta(hours=1)).strftime(stamp)),
            ("ets", (last + timedelta(hours=1)).strftime(stamp)), ("tz", "UTC"),
            ("format", "onlycomma"), ("missing", "empty"), ("latlon", "no"), ("elev", "no")]


def model_params(latitude: float, longitude: float, first: datetime, last: datetime) -> dict:
    # Rounded to 0.01 degree (about 1 km), finer than the model grid: Open-Meteo
    # never receives the exact site, and loses nothing it could use.
    return {"latitude": f"{latitude:.2f}", "longitude": f"{longitude:.2f}",
            "start_date": first.date().isoformat(), "end_date": last.date().isoformat(),
            "hourly": MODEL_HOURLY, "wind_speed_unit": "ms", "timezone": "GMT"}


# --- Judging -------------------------------------------------------------------------

def meets(channel: str, result: dict | None) -> bool | None:
    """Whether a comparison meets the channel's declared target; None with too few hours."""
    if not result or result["n"] < MIN_HOURS:
        return None
    target = TARGETS[channel]
    if channel == "wind":
        return result["r"] is not None and result["r"] >= target["r"]
    return abs(result["bias"]) <= target["bias"] and result["rmse"] <= target["rmse"]


HINTS = {
    "temperature": "Sunshine, or a wall, window or vent nearby, warming the sensor is the "
                   "usual cause.",
    "humidity": "Check the temperature result first: a sensor that runs warm reads too dry. "
                "The maker also warns that long spells of very damp air can offset the "
                "humidity reading for a while.",
    "pressure": "A steady offset usually means the height above sea level in the sensor's "
                "barometric setting is missing or wrong (about 0.12 hPa per metre).",
    "wind": "Check that the impeller spins freely and the vane can turn the sensor into the wind.",
}


def _difference(channel: str, bias: float) -> str:
    unit = LABELS[channel][1]
    word = {"temperature": ("warmer", "cooler"), "humidity": ("damper", "drier")}.get(
        channel, ("higher", "lower"))[0 if bias > 0 else 1]
    return f"{abs(bias):.1f} {unit} {word}"


def _target_text(channel: str) -> str:
    target, unit = TARGETS[channel], LABELS[channel][1]
    if channel == "wind":
        return f"correlation at least {target['r']:g}; size not judged"
    return f"mean within ±{target['bias']:g} {unit}, RMSE at most {target['rmse']:g} {unit}"


def verdict(channel: str, measured: dict, modelled: dict, km: int) -> tuple[str, str]:
    """PASS, CHECK, FAIL or NO DATA, with a plain-English sentence.

    Only measured data can pass or fail the sensor: the model can raise a
    question (CHECK) but never settle one."""
    on_station, on_model = meets(channel, measured), meets(channel, modelled)
    if on_station is True:
        label = "PASS"
    elif on_station is False:
        label = "CHECK" if on_model is True else "FAIL"
    else:
        label = "NO DATA" if on_model is None else "CHECK"
    if label == "NO DATA":
        return label, f"Not enough matched hours to judge (needs at least {MIN_HOURS})."
    lead = {"PASS": "Within target.", "CHECK": "Needs a check.", "FAIL": "Outside target."}[label]
    station = f"the official station {km} km away"
    if channel == "wind":
        best = measured if on_station is not None else modelled
        source = station if on_station is not None else "the model at the sensor"
        follows = "rises and falls with" if meets("wind", best) else "follows only weakly"
        text = (f"{lead} Its hourly wind {follows} {source} (correlation {best['r'] or 0:.2f}; "
                f"target at least {TARGETS['wind']['r']:g}).")
        if best["reference_mean"]:
            text += (f" It reads {best['sensor_mean'] / best['reference_mean']:.0%} of that "
                     "10 m wind on average, as expected for a sensor 1.5 m up among "
                     "obstacles, so the size of the wind is not judged.")
        return label, text if label == "PASS" else f"{text} {HINTS['wind']}"
    unit = LABELS[channel][1]
    if on_station is None:
        text = (f"{lead} No station hours could be matched. Against the model at the sensor "
                f"it reads {_difference(channel, modelled['bias'])} on average (RMSE "
                f"{modelled['rmse']:.1f} {unit}); a model alone cannot pass or fail the sensor.")
    else:
        text = (f"{lead} Against {station} it reads {_difference(channel, measured['bias'])} "
                f"on average, RMSE {measured['rmse']:.1f} {unit} (target: "
                f"{_target_text(channel)}).")
        if on_model is True and label == "CHECK":
            text += (" It does meet the target against the model at the sensor, so the "
                     "distance to the station, or its open airfield, may explain the gap.")
        elif on_model is True:
            text += " It also meets the target against the model at the sensor."
        elif on_model is False and label == "FAIL":
            text += " It misses the target against the model at the sensor too."
        elif on_model is False:
            text += (" Against the model at the sensor it misses the target; models smooth "
                     "out local effects.")
    return label, text if label == "PASS" else f"{text} {HINTS[channel]}"


# --- Privacy ---------------------------------------------------------------------------

NUMBER = re.compile(r"-?\d+\.\d+")


def _written_as(text: str, value: float, decimals: range) -> list[str]:
    """Whole numbers in text that are this coordinate written to that many decimals."""
    return [token for token in NUMBER.findall(text)
            if len(token.split(".")[1]) in decimals
            and token.lstrip("-") == f"{abs(value):.{len(token.split('.')[1])}f}"]


def location_leaks(text: str, site: dict, station: str | None) -> list[str]:
    """Every way the site's coordinates or the station's identity appear in text.

    Numbers are matched whole, so a pressure of 1020.128 is not mistaken for a
    longitude of -0.128. Two decimals (about 1 km, what Open-Meteo is sent) count
    only as a latitude-longitude pair: on its own 0.13 is just a small number."""
    latitude, longitude = float(site["latitude"]), float(site["longitude"])
    found = _written_as(text, latitude, range(3, 9)) + _written_as(text, longitude, range(3, 9))
    pair = _written_as(text, latitude, range(2, 3)), _written_as(text, longitude, range(2, 3))
    if all(pair):
        found += pair[0] + pair[1]
    if station:
        found += [word for word in (station, STATIONS[station][0], "London") if word in text]
    return found


# --- The report ------------------------------------------------------------------------

def _rounded(result: dict, meets_target: bool | None) -> dict:
    out = {key: (round(value, 6) if isinstance(value, float) else value)
           for key, value in result.items()}
    out["meets_target"] = meets_target
    return out


def build_report(*, sensor_hours, counts, station_hours, model_hours, km, pressure_note,
                 generated) -> dict:
    channels = {}
    for channel in CHANNELS:
        measured = compare(sensor_hours, station_hours, channel)
        modelled = compare(sensor_hours, model_hours, channel)
        label, sentence = verdict(channel, measured, modelled, km)
        channels[channel] = {
            "verdict": label, "summary": sentence, "unit": LABELS[channel][1],
            "target": TARGETS[channel],
            "measured": _rounded(measured, meets(channel, measured)),
            "modelled": _rounded(modelled, meets(channel, modelled)),
        }
    labels = [channels[c]["verdict"] for c in CHANNELS]
    hours = sorted(sensor_hours)
    return {
        "kind": "Climate Mesh field check",
        "generated_utc": generated.isoformat(timespec="seconds"),
        "summary": f"Verdicts for the {len(CHANNELS)} channels: " + ", ".join(
            f"{labels.count(label)} {label}" for label in ("PASS", "CHECK", "FAIL", "NO DATA")
            if labels.count(label)) + ".",
        "period_utc": {"first_hour": hours[0].isoformat(), "last_hour": hours[-1].isoformat()},
        "sensor": {"readings": counts["readings"], "hours_with_enough_data": len(hours),
                   "rejected_as_implausible": counts["rejected"], "pressure": pressure_note},
        "references": {
            "measured": {"what": "the nearest official airport weather station: METAR "
                                 "reports from the Iowa Environmental Mesonet (IEM) "
                                 "ASOS/METAR archive",
                         "distance_km": km},
            "modelled": {"what": "Open-Meteo historical forecast for the sensor's location, "
                                 "coordinates rounded to 0.01 degree before sending",
                         "attribution": "Weather data by Open-Meteo.com (CC BY 4.0)"},
        },
        "rules": {"times": "UTC", "minimum_minutes_per_hour": MIN_MINUTES,
                  "minimum_matched_hours": MIN_HOURS},
        "channels": channels,
    }


def _fmt(value, signed: bool = False) -> str:
    if value is None:
        return "n/a"
    return f"{value:+.2f}" if signed else f"{value:.2f}"


def _when(stamp: str) -> str:
    return datetime.fromisoformat(stamp).strftime("%d %b %Y %H:%M")


SOURCES = [
    "WMO (2014). Guide to Meteorological Instruments and Methods of Observation "
    "(WMO-No. 8), Part I, Chapter 1, Annex 1.B: siting classifications (also ISO 19289), "
    "and Chapter 4, Annex 4.B: humidity formulae.",
    "Regulation (EU) 2017/373, Annex V, MET.TR.205 and MET.TR.210: METAR temperatures in "
    "whole degrees, QNH rounded down to the whole hPa, wind as a 10-minute mean in knots.",
    "Directive 2008/50/EC, Annex VII: an hourly value needs 75 % (45 minutes) of valid data.",
    "Bell, S., Cornford, D. and Bastin, L. (2015). How good are citizen weather stations? "
    "Addressing a biased opinion. Weather 70(3), 75-84. doi:10.1002/wea.2316.",
    "Vernier. Go Direct Weather System (GDX-WTHR) user manual: accuracy, the barometric "
    "pressure formula, and the recommended 5-60 °C and 20-80 %RH range.",
    "Iowa Environmental Mesonet ASOS/METAR archive, mesonet.agron.iastate.edu; Open-Meteo "
    "Historical Forecast API, open-meteo.com.",
]


def report_markdown(report: dict) -> str:
    km = report["references"]["measured"]["distance_km"]
    period = report["period_utc"]
    lines = [
        "# Climate Mesh field check", "",
        "Hourly comparison of the physical sensor with the nearest official weather station "
        f"({km} km away, measured) and with Open-Meteo at the sensor (modelled), "
        f"{_when(period['first_hour'])} to {_when(period['last_hour'])} UTC.", "",
        report["summary"], "",
        "| Channel | Verdict | In plain English |", "|---|---|---|",
    ]
    for channel in CHANNELS:
        entry = report["channels"][channel]
        lines.append(f"| {LABELS[channel][0]} | **{entry['verdict']}** | {entry['summary']} |")
    lines += [
        "", "PASS needs the measured station; the model can only raise a question (CHECK).", "",
        "![Hourly sensor values against the measured and modelled references, with the "
        "differences](figure.png)", "",
        "## Results", "",
        "| Channel | Reference | Hours | Bias | MAE | RMSE | r | Target | Meets it |",
        "|---|---|---:|---:|---:|---:|---:|---|---|",
    ]
    for channel in CHANNELS:
        name, unit = LABELS[channel]
        for key, label in (("measured", f"Measured: official station, {km} km"),
                           ("modelled", "Modelled: Open-Meteo at the sensor")):
            result = report["channels"][channel][key]
            meets_target = {True: "yes", False: "no", None: "too few hours"}[result["meets_target"]]
            lines.append(f"| {name} ({unit}) | {label} | {result['n']} | "
                         f"{_fmt(result['bias'], True)} | {_fmt(result['mae'])} | "
                         f"{_fmt(result['rmse'])} | {_fmt(result['r'])} | "
                         f"{_target_text(channel)} | {meets_target} |")
    sensor = report["sensor"]
    rejected = sum(sensor["rejected_as_implausible"].values())
    lines += [
        "",
        "Bias is the average of sensor minus reference (positive: the sensor reads higher). "
        "MAE is the average size of the difference; RMSE is similar but weights big misses "
        "more. r, the Pearson correlation, is 1 when the two rise and fall together.", "",
        "## Data used", "",
        f"- Sensor: {sensor['readings']:,} readings; {sensor['hours_with_enough_data']} hours "
        f"had readings in at least {MIN_MINUTES} of their 60 minutes; {rejected} values were "
        f"dropped as physically implausible. Pressure: {sensor['pressure']}.",
        f"- Measured: {report['references']['measured']['what']}, about {km} km away. Which "
        "station it is stays in the private folder, so this report cannot place the sensor.",
        f"- Modelled: {report['references']['modelled']['what']}. "
        f"{report['references']['modelled']['attribution']}.", "",
        "## How hours are matched", "",
        "- Times are UTC. Each hour H takes what falls in the hour centred on it, from H-30 min "
        "up to H+30 min.",
        f"- Sensor: the mean of every reading in that window, used only if the readings cover "
        f"at least {MIN_MINUTES} of its 60 minutes (the 75 % rule for hourly values).",
        "- Station: the mean of the reports in the window, usually two (at :50 and :20).",
        "- Model: Open-Meteo's value for H, which is an instant value.",
        "- An hour missing on either side is left out, never filled in. A channel needs at "
        f"least {MIN_HOURS} matched hours for a verdict.", "",
        "## Conversions", "",
        "- Station temperature and dew point are whole degrees Celsius in the METAR; the "
        "archive serves them in Fahrenheit and they are converted back exactly.",
        "- Station humidity is worked out from its temperature and dew point (WMO Magnus "
        "formula, over water). Whole-degree rounding makes it uncertain by about 3 %RH.",
        "- Station pressure is QNH: reduced to sea level with the standard atmosphere and "
        "rounded down to a whole hPa, so 0.5 hPa is added to centre it. Model pressure is "
        "mean-sea-level pressure; the two methods differ by under 0.3 hPa at these heights.",
        "- Wind: the station's 10-minute mean at 10 m, knots times 0.5144 to m/s; the model's "
        "10 m wind; the sensor's impeller about 1.5 m up.", "",
        "## Targets and why", "",
        "- Temperature, mean within 1 °C and RMSE at most 1.5 °C: siting more than 10 m from "
        "buildings (WMO class 3) can add up to 1 °C; the station's whole-degree rounding and "
        "the distance add hour-to-hour scatter.",
        "- Humidity, mean within 5 %RH and RMSE at most 8 %RH: 1 °C of siting error is about "
        "6 %RH in damp air (80-90 %RH); good amateur stations stay within 4 %RH of a "
        "reference (Bell et al. 2015); the station's own figure is uncertain by about 3 %RH.",
        "- Pressure, mean within 1 hPa and RMSE at most 1.5 hPa: the sensor's stated accuracy "
        "is 0.2 hPa and sea-level pressure changes very little over a few kilometres; the "
        "rest allows for the height setting and the station's rounding.",
        "- Wind, correlation at least 0.6: WMO puts wind measured near 2 m in class 4 or 5, "
        "where siting changes the speed by more than half or by an unknown amount, so only "
        "whether the sensor follows windy and calm hours is judged. 0.6 is our own choice.", "",
        "## Limits", "",
        f"- One sensor, one site, a few days: a check of the sensor and its siting, not a "
        f"calibration. The station is {km} km away on an open airfield and the model "
        "averages over a kilometre or more, so both differ from the site for real reasons.",
        "- The sensor has no radiation screen; sunshine can warm it (poorly shielded amateur "
        "stations read over 1 °C warm in daytime in Bell et al. 2015).",
        "- The maker recommends 5-60 °C and 20-80 %RH; long spells outside that, especially "
        "very damp air, can offset the humidity reading for a while.",
        "- Targets were set before any field data existed and are not tuned to the results.", "",
        "## Sources", "",
        *[f"{i}. {source}" for i, source in enumerate(SOURCES, 1)], "",
        f"Generated {report['generated_utc']} by scripts/field_check.py. This report holds no "
        "coordinates, place names or station names: the only location fact is the distance "
        "to the station, in whole kilometres.", "",
    ]
    return "\n".join(lines)


# --- The figure --------------------------------------------------------------------------

# Colour-blind-safe categorical pair (validated for CVD separation) plus a
# near-black for the sensor itself; the modelled line is also dashed.
SENSOR_INK, MEASURED_INK, MODELLED_INK = "#191919", "#257de0", "#f47230"
FIGURE_STYLE = {"font.size": 9, "axes.edgecolor": "#b0b0b0", "axes.labelcolor": "#191919",
                "xtick.color": "#666666", "ytick.color": "#666666"}


def make_figure(sensor_hours: dict, station_hours: dict, model_hours: dict, km: int,
                verdicts: dict):
    """Per channel: the hourly values (sensor, measured, modelled) over the differences.
    Call inside ``matplotlib.rc_context(FIGURE_STYLE)``."""
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch

    first, last = min(sensor_hours), max(sensor_hours)
    hours = [first + timedelta(hours=i)
             for i in range(int((last - first).total_seconds() // 3600) + 1)]

    def series(source: dict, channel: str) -> list[float]:
        values = [source.get(hour, {}).get(channel) for hour in hours]
        return [math.nan if value is None else value for value in values]   # gaps stay gaps

    figure, axes = plt.subplots(8, 1, figsize=(10, 14), sharex=True,
                                gridspec_kw={"height_ratios": [2.2, 1] * 4})
    measured_label = f"Official station, {km} km away (measured)"
    modelled_label = "Open-Meteo at the sensor (modelled)"
    for i, channel in enumerate(CHANNELS):
        name, unit = LABELS[channel]
        values, below = axes[2 * i], axes[2 * i + 1]
        sensor = series(sensor_hours, channel)
        measured, modelled = series(station_hours, channel), series(model_hours, channel)
        values.plot(hours, measured, color=MEASURED_INK, lw=1.3)
        values.plot(hours, modelled, color=MODELLED_INK, lw=1.3, ls=(0, (4, 2)))
        values.plot(hours, sensor, color=SENSOR_INK, lw=1.8)
        values.set_ylabel(f"{name}\n({unit})")
        values.set_title(f"{name}: {verdicts[channel]}", loc="left", fontsize=10,
                         fontweight="bold", color=SENSOR_INK)
        below.plot(hours, [s - m for s, m in zip(sensor, measured)], color=MEASURED_INK, lw=1.2)
        below.plot(hours, [s - d for s, d in zip(sensor, modelled)], color=MODELLED_INK,
                   lw=1.2, ls=(0, (4, 2)))
        below.axhline(0, color="#999999", lw=0.8)
        if channel == "wind":
            below.set_ylabel(f"Sensor minus\nreference ({unit})\nnot judged")
        else:
            band = TARGETS[channel]["bias"]
            below.axhspan(-band, band, color="#e8e8e8", zorder=0, lw=0)
            below.set_ylabel(f"Sensor minus\nreference ({unit})")
        for axis in (values, below):
            axis.grid(True, color="#e6e6e6", lw=0.6)
            axis.spines[["top", "right"]].set_visible(False)
    axes[-1].xaxis.set_major_formatter(mdates.DateFormatter("%d %b\n%H:%M"))
    axes[-1].set_xlabel("Time (UTC)")
    handles = [Line2D([], [], color=SENSOR_INK, lw=1.8, label="This sensor"),
               Line2D([], [], color=MEASURED_INK, lw=1.3, label=measured_label),
               Line2D([], [], color=MODELLED_INK, lw=1.3, ls=(0, (4, 2)), label=modelled_label),
               Patch(color="#e8e8e8", label="Target band for the mean difference")]
    figure.legend(handles=handles, loc="upper center", ncol=2, frameon=False,
                  bbox_to_anchor=(0.5, 0.975))
    figure.suptitle("Field check: hourly sensor values against measured and modelled references",
                    fontsize=12, fontweight="bold", y=0.995)
    figure.tight_layout(rect=(0, 0, 1, 0.945))
    return figure


# --- Analysis ------------------------------------------------------------------------------

def analyse(*, readings_csv, site: dict, station: str | None = None, pressure: str = "sea-level",
            out_dir=None, metar_file=None, model_file=None, offline: bool = False,
            folder=FOLDER) -> dict:
    """Compare the kept readings with both references and write the three report files."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.text import Text

    folder = Path(folder)
    latitude, longitude = float(site["latitude"]), float(site["longitude"])
    sensor_hours, counts = sensor_hourly(read_sensor_csv(readings_csv))
    if not sensor_hours:
        raise SystemExit(f"No hour has sensor readings in at least {MIN_MINUTES} of its "
                         "minutes, so there is nothing to compare yet.")
    first, last = min(sensor_hours), max(sensor_hours)
    code, km = nearest_station(latitude, longitude, station)
    saved = folder / "references"
    if metar_file is not None:
        metar_text = Path(metar_file).read_text(encoding="utf-8")
    elif offline:
        metar_text = (saved / "metar.csv").read_text(encoding="utf-8")
    else:
        metar_text = _download(IEM_URL, metar_params(code, first, last))
        saved.mkdir(parents=True, exist_ok=True)
        (saved / "metar.csv").write_text(metar_text, encoding="utf-8")
    if model_file is not None:
        model = json.loads(Path(model_file).read_text(encoding="utf-8"))
    elif offline:
        model = json.loads((saved / "model.json").read_text(encoding="utf-8"))
    else:
        model = json.loads(_download(MODEL_URL, model_params(latitude, longitude, first, last)))
        model = {key: value for key, value in model.items() if key not in ("latitude", "longitude")}
        saved.mkdir(parents=True, exist_ok=True)
        (saved / "model.json").write_text(json.dumps(model), encoding="utf-8")
    station_hours = station_hourly(parse_metar_csv(metar_text))
    if not station_hours:
        print("Warning: the station download held no reports; only the model can be compared.")
    model_hours = parse_open_meteo(model)

    if pressure == "station":
        height = site.get("height_m")
        if height is None:
            if model.get("elevation") is None:
                raise SystemExit("--pressure station needs --height: the sensor's height "
                                 "above sea level in metres")
            height = float(model["elevation"]) + 1.5
            how = "the model's ground height plus 1.5 m (give --height for a better figure)"
        else:
            how = "the sensor's height above sea level from the private site file"
        for row in sensor_hours.values():
            if "pressure" in row:
                row["pressure"] = sea_level_pressure(row["pressure"], float(height))
        note = f"station pressure reduced to sea level here using {how}"
    else:
        note = ("the sensor's barometric channel, which the sensor reduces to sea level with the "
                "height set in its barometric calibration")

    report = build_report(sensor_hours=sensor_hours, counts=counts, station_hours=station_hours,
                          model_hours=model_hours, km=km, pressure_note=note,
                          generated=datetime.now(timezone.utc))
    markdown = report_markdown(report)
    with matplotlib.rc_context(FIGURE_STYLE):
        figure = make_figure(sensor_hours, station_hours, model_hours, km,
                             {c: report["channels"][c]["verdict"] for c in CHANNELS})
        try:
            figure.canvas.draw()                  # fills in the tick labels
            figure_text = [t.get_text() for t in figure.findobj(Text) if t.get_text()]
            leaks = location_leaks("\n".join([markdown, json.dumps(report, ensure_ascii=False),
                                              *figure_text]), site, code)
            if leaks:
                raise LocationLeak("refusing to write a report that would place the sensor "
                                   f"({len(leaks)} location strings found)")
            out_dir = Path(out_dir) if out_dir else REPORTS / f"{first:%Y-%m-%d}_{last:%Y-%m-%d}"
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "report.md").write_text(markdown, encoding="utf-8")
            (out_dir / "report.json").write_text(
                json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            figure.savefig(out_dir / "figure.png", dpi=150, facecolor="white",
                           metadata={"Software": None})
        finally:
            plt.close(figure)
    return {"report": report, "markdown": markdown, "figure_text": figure_text, "out_dir": out_dir}


# --- Logging on the Pi -------------------------------------------------------------------

def last_logged_timestamp(csv_path, *, repair: bool = True) -> str | None:
    """The newest timestamp kept. With ``repair``, first drops a last line that a
    power cut left unfinished, so appending can carry on cleanly."""
    path = Path(csv_path)
    if not path.exists():
        return None
    with path.open("rb+" if repair else "rb") as handle:
        size = handle.seek(0, os.SEEK_END)
        start = max(0, size - 4096)
        handle.seek(start)
        tail = handle.read()
        if repair and tail and not tail.endswith(b"\n"):
            cut = tail.rfind(b"\n") + 1
            handle.truncate(start + cut)
            tail = tail[:cut]
    complete = tail if tail.endswith(b"\n") else tail[:tail.rfind(b"\n") + 1]
    lines = complete.splitlines()
    if not lines:
        return None
    stamp = lines[-1].split(b",", 1)[0].decode("utf-8", "replace")
    return None if stamp == CSV_FIELDS[0] else stamp


def harvest(db_path, csv_path) -> int:
    """Append the engine's hardware readings newer than the last one kept."""
    db_path, csv_path = Path(db_path), Path(csv_path)
    if not db_path.exists():
        return 0
    since = last_logged_timestamp(csv_path) or ""
    try:
        with closing(sqlite3.connect(str(db_path), timeout=10)) as db:
            rows = db.execute(
                "SELECT timestamp, temperature, humidity, barometric_pressure, wind_speed "
                "FROM sensor_readings WHERE source = 'hardware' AND timestamp > ? "
                "ORDER BY timestamp", (since,)).fetchall()
    except sqlite3.Error:
        return 0                              # the engine has not created its tables yet
    if not rows:
        return 0
    fresh = not csv_path.exists() or csv_path.stat().st_size == 0
    with csv_path.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        if fresh:
            writer.writerow(CSV_FIELDS)
        writer.writerows(rows)
        handle.flush()
        os.fsync(handle.fileno())
    return len(rows)


def load_state(folder) -> dict:
    try:
        return json.loads((Path(folder) / STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(folder, state: dict) -> None:
    partial = Path(folder) / (STATE + ".tmp")
    partial.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    os.replace(partial, Path(folder) / STATE)


def _running(pid) -> bool:
    """Whether pid is a live logger; a pid reused after a reboot does not count."""
    if not pid or os.name != "posix":
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    command = Path(f"/proc/{pid}/cmdline")
    if command.exists():
        try:
            return b"field_check" in command.read_bytes()
        except OSError:
            return False
    return True


def _die_with_parent():
    """Linux: a function for the child to run before exec, so a logger that is
    killed takes its engine with it and the sensor is freed. prctl is looked up
    here, in the parent: the child makes one C call and imports nothing, which
    stays safe even if the parent has other threads."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        import ctypes
        prctl = ctypes.CDLL("libc.so.6", use_errno=True).prctl
    except (OSError, AttributeError):
        return None
    terminate = int(signal.SIGTERM)
    return lambda: prctl(1, terminate)          # 1 = PR_SET_PDEATHSIG


def _start_engine(argv: list[str], folder: Path) -> subprocess.Popen:
    env = dict(os.environ, CLIMATE_MESH_DB=str(folder / ENGINE_DB), PYTHONUNBUFFERED="1")
    with (folder / ENGINE_LOG).open("a", encoding="utf-8") as log:
        return subprocess.Popen(argv, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT,
                                preexec_fn=_die_with_parent())


def _stop_engine(engine: subprocess.Popen | None) -> None:
    """Ctrl-C first, so run.py closes the sensor; harder only if it does not exit."""
    if engine is None or engine.poll() is not None:
        return
    if os.name == "posix":
        engine.send_signal(signal.SIGINT)
    else:
        engine.terminate()
    try:
        engine.wait(timeout=20)
    except subprocess.TimeoutExpired:
        engine.terminate()
        try:
            engine.wait(timeout=5)
        except subprocess.TimeoutExpired:
            engine.kill()
            engine.wait()


def _clock_warning() -> None:
    try:
        answer = subprocess.run(["timedatectl", "show", "-p", "NTPSynchronized", "--value"],
                                capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return
    if answer == "no":
        print("Warning: this Pi's clock is not synchronised with internet time, and the "
              "comparison needs the right time. Keep the Pi on Wi-Fi or fit its clock battery.")


def run_log(days: float = 5.0, folder=FOLDER, *, engine_argv: list[str] | None = None,
            poll_seconds: float = 60.0, stale_seconds: float = 600.0, sleep=time.sleep) -> int:
    """Run the engine in hardware mode and keep every hardware reading until the end
    time. Stopping (Ctrl-C, SIGTERM, `stop`) keeps everything; running again resumes
    to the same end time."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    state = load_state(folder)
    if _running(state.get("pid")):
        print(f"A field check is already logging (process {state['pid']}); see `status`.")
        return 1
    if state.get("finished"):
        print("This field check has finished: analyse it, then move the field_check "
              "folder somewhere safe before starting another.")
        return 1
    now = datetime.now(timezone.utc)
    if state.get("ends_utc"):
        ends = datetime.fromisoformat(state["ends_utc"])
        print(f"Resuming the field check started {state['started_utc'][:16]} UTC; "
              f"it ends {ends:%Y-%m-%d %H:%M} UTC.")
    else:
        ends = now + timedelta(days=days)
        state = {"started_utc": now.isoformat(timespec="seconds"),
                 "ends_utc": ends.isoformat(timespec="seconds"), "days": days}
        print(f"Starting a {days:g}-day field check; it ends {ends:%Y-%m-%d %H:%M} UTC. "
              "Stop it any time with Ctrl-C or `field_check.py stop`; `log` resumes it.")
    _clock_warning()
    csv_path, db_path = folder / READINGS, folder / ENGINE_DB
    last_logged_timestamp(csv_path)               # repairs a line cut off by a power cut
    argv = engine_argv or [sys.executable, str(ROOT / "run.py"), "--mode", "hardware"]
    state["pid"] = os.getpid()
    save_state(folder, state)
    engine, kept, finished, hinted = None, 0, False, False
    try:
        engine = _start_engine(argv, folder)
        began = last_new = time.monotonic()
        next_progress = last_new + 3600
        while True:
            new = harvest(db_path, csv_path)
            kept += new
            if new:
                last_new = time.monotonic()
            if datetime.now(timezone.utc) >= ends:
                finished = True
                break
            if not kept and not hinted and time.monotonic() - began > 120:
                hinted = True
                print("No sensor readings yet. Is the GDX-WTHR plugged in and switched on, and "
                      "is no other program using it (systemctl --user stop "
                      "climate-mesh-engine)? Details in field_check/engine.log.")
            quiet = time.monotonic() - last_new > stale_seconds
            if engine.poll() is not None or quiet:
                why = (f"no sensor reading for {stale_seconds / 60:g} minutes" if quiet
                       else "the engine stopped")
                print(f"{why}; restarting the engine, which re-opens the sensor "
                      "(details in field_check/engine.log).")
                _stop_engine(engine)
                engine = _start_engine(argv, folder)
                last_new = time.monotonic()
            if time.monotonic() >= next_progress:
                next_progress += 3600
                print(f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC: {kept:,} readings kept "
                      f"this session; ends {ends:%Y-%m-%d %H:%M} UTC.")
            sleep(poll_seconds)
    except KeyboardInterrupt:
        print("Stopping.")
    finally:
        _stop_engine(engine)
        kept += harvest(db_path, csv_path)
        state.pop("pid", None)
        if finished:
            state["finished"] = True
        save_state(folder, state)
    if finished:
        print(f"Finished. {kept:,} readings kept this session. Next, on a computer with "
              "internet: python scripts/field_check.py analyse --lat <lat> --lon <lon>")
    else:
        print(f"Stopped. {kept:,} readings kept this session, and nothing is lost. "
              "Resume with: python scripts/field_check.py log")
    return 0


def status(folder) -> int:
    folder = Path(folder)
    state = load_state(folder)
    if not state:
        print("No field check has been started in this folder.")
        return 0
    if _running(state.get("pid")):
        now = f"logging (process {state['pid']})"
    elif state.get("finished"):
        now = "finished"
    else:
        now = "paused: resume with python scripts/field_check.py log"
    print(f"Field check: {now}")
    print(f"Started {state['started_utc'][:16]} UTC; ends {state['ends_utc'][:16]} UTC.")
    readings = folder / READINGS
    if readings.exists():
        hours, counts = sensor_hourly(read_sensor_csv(readings))
        last = last_logged_timestamp(readings, repair=False)
        age = ""
        if last:
            seconds = (datetime.now(timezone.utc) - datetime.fromisoformat(last)).total_seconds()
            age = f", the last {seconds:,.0f} s ago"
        print(f"Readings kept: {counts['readings']:,}{age}. Hours with enough data: {len(hours)}.")
    else:
        print("No readings kept yet.")
    return 0


def stop(folder) -> int:
    pid = load_state(folder).get("pid")
    if not _running(pid):
        print("No field check is logging right now.")
        return 0
    os.kill(pid, signal.SIGTERM)
    for _ in range(120):
        time.sleep(0.5)
        if not _running(pid):
            print("Stopped. The readings are kept; resume with: python scripts/field_check.py log")
            return 0
    print("The logger has not stopped after 60 s; check it with `status`.")
    return 1


def _interrupt(signum, frame):
    raise KeyboardInterrupt


# --- Command line ------------------------------------------------------------------------

def _shown(path: Path) -> str:
    try:
        return str(Path(path).resolve().relative_to(ROOT))
    except ValueError:
        return str(path)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                     epilog="Full protocol: docs/field_check.md")
    parser.add_argument("--folder", type=Path, default=FOLDER,
                        help="private, git-ignored folder for readings, the site and downloads")
    commands = parser.add_subparsers(dest="command", required=True)
    log = commands.add_parser("log", help="on the Pi: run the engine and keep every sensor reading")
    log.add_argument("--days", type=float, default=5.0,
                     help="length of a new check in days (3 to 7 advised; ignored on resume)")
    commands.add_parser("status", help="show how far the check has got")
    commands.add_parser("stop", help="stop a running log; `log` resumes it")
    an = commands.add_parser("analyse", help="compare the readings with measured and modelled data")
    an.add_argument("--lat", type=float, help="sensor latitude (saved to the private site file)")
    an.add_argument("--lon", type=float, help="sensor longitude (saved to the private site file)")
    an.add_argument("--pressure", choices=["sea-level", "station"],
                    help="sea-level (default): the sensor's barometric calibration holds its "
                         "height; station: it holds 0 m, so reduce it here with --height")
    an.add_argument("--height", type=float, help="sensor height above sea level, metres")
    an.add_argument("--station", choices=sorted(STATIONS), help="instead of the nearest station")
    an.add_argument("--readings", type=Path, help="default: <folder>/readings.csv")
    an.add_argument("--out", type=Path, help="default: evidence/field-check/<first>_<last>/")
    an.add_argument("--offline", action="store_true", help="reuse the last downloads")
    an.add_argument("--metar-file", type=Path, help="use this saved IEM METAR CSV")
    an.add_argument("--model-file", type=Path, help="use this saved Open-Meteo JSON")
    args = parser.parse_args(argv)
    folder = args.folder

    if args.command in ("log", "stop") and os.name != "posix":
        print("`log` and `stop` run on the Raspberry Pi (Linux).")
        return 2
    if args.command == "status":
        return status(folder)
    if args.command == "stop":
        return stop(folder)
    if args.command == "log":
        if not 0 < args.days <= 31:
            parser.error("--days must be more than 0 and at most 31")
        signal.signal(signal.SIGTERM, _interrupt)
        if signal.getsignal(signal.SIGHUP) is not signal.SIG_IGN:   # nohup keeps it ignored
            signal.signal(signal.SIGHUP, _interrupt)
        return run_log(args.days, folder)

    site_file = folder / "site.json"
    try:
        site = json.loads(site_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        site = {}
    given = {"latitude": args.lat, "longitude": args.lon, "height_m": args.height,
             "pressure": args.pressure, "station": args.station}
    if any(value is not None for value in given.values()):
        site.update({key: value for key, value in given.items() if value is not None})
        folder.mkdir(parents=True, exist_ok=True)
        site_file.write_text(json.dumps(site, indent=2) + "\n", encoding="utf-8")
    if site.get("latitude") is None or site.get("longitude") is None:
        parser.error("give the sensor's location once with --lat and --lon; it is kept only "
                     f"in {_shown(site_file)}, which git ignores")
    outcome = analyse(readings_csv=args.readings or folder / READINGS, site=site,
                      station=site.get("station"), pressure=site.get("pressure") or "sea-level",
                      out_dir=args.out, metar_file=args.metar_file, model_file=args.model_file,
                      offline=args.offline, folder=folder)
    print(f"Report (no location in it): {_shown(outcome['out_dir'])}/report.md")
    for channel in CHANNELS:
        print(f"  {LABELS[channel][0]:<22} {outcome['report']['channels'][channel]['verdict']}")
    print("Share the report folder; keep the field_check folder private.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
