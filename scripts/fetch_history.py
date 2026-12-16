"""Fetch unmodified public event arrays; never substitute invented data.

``--add-pollutants`` adds the UK DAQI inputs (hourly pollutant concentrations,
with a whole preceding day of lead-in) to fixtures that predate them, leaving
every existing key exactly as stored, so earlier calibration stages replay on
unchanged inputs. ``--check`` refetches everything and reports differences.
"""
from __future__ import annotations

import argparse
import difflib
import json
import sys
import urllib.parse
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ai.anomaly_model import (
    ARCHIVE_AIR_URL, ARCHIVE_LAT, ARCHIVE_LON, ARCHIVE_WEATHER_HOURLY,
    ARCHIVE_WEATHER_URL,
)
from config.nodes import NODES
from sensors import daqi
from sensors.api_adapter import ApiUnavailable, _http_get_json

ROOT = Path(__file__).resolve().parent.parent
EVENTS = {
    "flood-2021-07-12": ("2021-07-12", "2021-07-12", "London flash floods, 12 July 2021"),
    "heat-2022-07-19": ("2022-07-18", "2022-07-19", "UK record heat, 18-19 July 2022"),
    "storm-2022-02-18": ("2022-02-18", "2022-02-18", "Storm Eunice, 18 February 2022"),
    "holdout-2023-03-06": ("2023-03-06", "2023-03-12", "Held-out March 2023"),
    "holdout-2023-06-05": ("2023-06-05", "2023-06-11", "Held-out June 2023"),
    "holdout-2023-09-04": ("2023-09-04", "2023-09-10", "Held-out September 2023"),
    "holdout-2023-12-04": ("2023-12-04", "2023-12-10", "Held-out December 2023"),
    "holdout-2024-03-04": ("2024-03-04", "2024-03-10", "Test March 2024"),
    "holdout-2024-06-03": ("2024-06-03", "2024-06-09", "Test June 2024"),
    "holdout-2024-09-02": ("2024-09-02", "2024-09-08", "Test September 2024"),
    "holdout-2024-12-02": ("2024-12-02", "2024-12-08", "Test December 2024"),
    "holdout-2025-03-03": ("2025-03-03", "2025-03-09", "Test March 2025"),
    "holdout-2025-06-02": ("2025-06-02", "2025-06-08", "Test June 2025"),
    "holdout-2025-09-01": ("2025-09-01", "2025-09-07", "Test September 2025"),
    "holdout-2025-12-01": ("2025-12-01", "2025-12-07", "Test December 2025"),
}
GRID_HOURLY = ("temperature_2m,relative_humidity_2m,precipitation,wind_speed_10m,"
               "wind_gusts_10m,pressure_msl,apparent_temperature")
POLLUTANT_HOURLY = ",".join(daqi.POLLUTANTS)
# One whole preceding day completes every 24-hour and 8-hour mean from the
# first scored hour (daqi.LEAD_IN_HOURS = 23 would be the minimum).
LEAD_IN_HOURS = 24
AIR_ATTRIBUTION = ("Air quality data by Open-Meteo.com, generated using Copernicus "
                   "Atmosphere Monitoring Service information")
GAUGE_URL = "https://environment.data.gov.uk/hydrology/id/stations.json"
GAUGE_PARAMS = {"observedProperty": "rainfall", "lat": 51.51, "long": -0.12,
                "dist": 16, "_limit": 100}


def json_text(payload):
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"


def without_retrieved(value):
    if isinstance(value, dict):
        return {k: without_retrieved(v) for k, v in value.items() if k != "retrieved_utc"}
    if isinstance(value, list):
        return [without_retrieved(v) for v in value]
    return value


def _getter(event_id, provenance):
    def get(kind, url, params, *, ea=False, attribution=None):
        full = url + "?" + urllib.parse.urlencode(params)
        try:
            result = _http_get_json(url, params, timeout=60)
        except ApiUnavailable as exc:
            raise ApiUnavailable(f"{event_id} {kind}: {full}: {exc}") from exc
        item = {"url": full,
                "licence": "Open Government Licence v3.0" if ea else "CC BY 4.0",
                "attribution": attribution or ("Contains Environment Agency data" if ea else
                                               "Weather data by Open-Meteo.com"),
                "retrieved_utc": datetime.now(timezone.utc).isoformat()}
        if kind in provenance:
            old = provenance[kind]
            old.setdefault("requests", [old["url"]]).append(full)
        else:
            provenance[kind] = item
        return result
    return get


def _windows(event_id):
    """Event request parameters and the preceding-30-local-date training window."""
    start, end, _ = EVENTS[event_id]
    common = {"latitude": ",".join(str(n["latitude"]) for n in NODES),
              "longitude": ",".join(str(n["longitude"]) for n in NODES),
              "start_date": start, "end_date": end, "timezone": "Europe/London"}
    training_end = date.fromisoformat(start) - timedelta(days=1)
    training_start = training_end - timedelta(days=29)
    cutoff = datetime.fromisoformat(start).replace(tzinfo=ZoneInfo("Europe/London"))
    train_begin = datetime.fromisoformat(training_start.isoformat()).replace(
        tzinfo=ZoneInfo("Europe/London"))
    train_common = {"latitude": ARCHIVE_LAT, "longitude": ARCHIVE_LON,
                    "start_date": train_begin.astimezone(timezone.utc).date().isoformat(),
                    "end_date": training_end.isoformat(), "timezone": "UTC"}
    return common, train_common, train_begin, cutoff, training_start, training_end


def fetch_pollutants(event_id, hours, training_times, get, eaqi_nodes, eaqi_training):
    """UK DAQI inputs for one event: node concentrations and training concentrations.

    Both start LEAD_IN_HOURS early so the 24-hour particle and 8-hour ozone
    means are complete on the first scored and first training hour. The
    returned hours must end exactly on the stored event and training hours,
    and the European AQI fetched alongside must equal the stored arrays hour
    for hour (``eaqi_nodes``, ``eaqi_training``): proof the new concentrations
    line up with the data earlier stages used. That EAQI copy is not stored.
    """
    start = EVENTS[event_id][0]
    common, train_common, train_begin, cutoff, _, _ = _windows(event_id)
    lead_date = (date.fromisoformat(start) - timedelta(days=1)).isoformat()
    requested = POLLUTANT_HOURLY + ",european_aqi"
    nodes_raw = get("pollutants", ARCHIVE_AIR_URL,
                    {**common, "start_date": lead_date, "hourly": requested},
                    attribution=AIR_ATTRIBUTION)
    if not isinstance(nodes_raw, list) or len(nodes_raw) != len(NODES):
        raise ValueError("pollutant response missing nodes")
    axis = nodes_raw[0]["hourly"]["time"]
    if len(axis) != LEAD_IN_HOURS + len(hours) or axis[LEAD_IN_HOURS:] != hours:
        raise ValueError("pollutant hours do not end on the event hours")
    nodes, cells = {}, {}
    for node, raw in zip(NODES, nodes_raw):
        if raw["hourly"]["time"] != axis:
            raise ValueError("pollutant hourly axes differ between nodes")
        arrays = {p: raw["hourly"][p] for p in daqi.POLLUTANTS}
        if any(len(v) != len(axis) for v in arrays.values()):
            raise ValueError("incomplete pollutant arrays")
        if raw["hourly"]["european_aqi"][LEAD_IN_HOURS:] != eaqi_nodes[node["node_id"]]:
            raise ValueError(f"{node['node_id']}: pollutant hours are not aligned with the "
                             "stored european_aqi hours")
        nodes[node["node_id"]] = arrays
        cells[node["node_id"]] = {"latitude": raw["latitude"], "longitude": raw["longitude"]}
    lead_begin = train_begin - timedelta(hours=LEAD_IN_HOURS)
    train_raw = get("pollutant_training", ARCHIVE_AIR_URL,
                    {**train_common,
                     "start_date": lead_begin.astimezone(timezone.utc).date().isoformat(),
                     "hourly": requested},
                    attribution=AIR_ATTRIBUTION)
    keep = [i for i, t in enumerate(train_raw["hourly"]["time"])
            if lead_begin <= datetime.fromisoformat(t).replace(tzinfo=timezone.utc) < cutoff]
    hourly = {k: [v[i] for i in keep] for k, v in train_raw["hourly"].items()}
    if hourly["time"][LEAD_IN_HOURS:] != training_times or len(hourly["time"]) != LEAD_IN_HOURS + 720:
        raise ValueError("training pollutants do not end on the 720 training hours")
    if hourly.pop("european_aqi")[LEAD_IN_HOURS:] != eaqi_training:
        raise ValueError("training pollutant hours are not aligned with the stored european_aqi")
    units = nodes_raw[0].get("hourly_units", {})
    return ({"hours": axis, "lead_in_hours": LEAD_IN_HOURS, "nodes": nodes, "cells": cells,
             "units": {p: units.get(p) for p in daqi.POLLUTANTS}},
            {"hourly": hourly, "lead_in_hours": LEAD_IN_HOURS, "timezone": "UTC",
             "latitude": ARCHIVE_LAT, "longitude": ARCHIVE_LON})


def add_pollutants(event_id, fixture):
    """A copy of ``fixture`` with pollutant blocks added; existing keys untouched."""
    provenance = {}
    pollutants, training = fetch_pollutants(
        event_id, fixture["hours"], fixture["training"]["weather"]["hourly"]["time"],
        _getter(event_id, provenance),
        {n: a["european_aqi"] for n, a in fixture["nodes"].items()},
        fixture["training"]["air"]["hourly"]["european_aqi"])
    merged = json.loads(json.dumps(fixture))
    merged["pollutants"] = pollutants
    merged["training"]["pollutants"] = training
    merged["provenance"].update(provenance)
    return merged


def fetch_event(event_id):
    start, end, title = EVENTS[event_id]
    provenance = {}
    get = _getter(event_id, provenance)
    common, train_common, train_begin, cutoff, training_start, training_end = _windows(event_id)
    weather = get("grid", ARCHIVE_WEATHER_URL,
                  {**common, "hourly": GRID_HOURLY, "wind_speed_unit": "ms"})
    air = get("air", ARCHIVE_AIR_URL, {**common, "hourly": "european_aqi"})
    if not isinstance(weather, list) or not isinstance(air, list):
        raise ValueError("multi-coordinate responses must be lists")
    if len(weather) != len(NODES) or len(air) != len(NODES):
        raise ValueError("multi-coordinate response missing nodes")
    hours = weather[0]["hourly"]["time"]
    nodes = {}
    for node, w, a in zip(NODES, weather, air):
        if w["hourly"]["time"] != hours or a["hourly"]["time"] != hours:
            raise ValueError("weather and air hourly axes differ")
        arrays = {k: w["hourly"][k] for k in GRID_HOURLY.split(",")}
        arrays["european_aqi"] = a["hourly"]["european_aqi"]
        if any(len(v) != len(hours) for v in arrays.values()):
            raise ValueError("incomplete hourly arrays")
        if any(v is None for k, values in arrays.items()
               if k not in ("european_aqi", "apparent_temperature") for v in values):
            raise ValueError("missing required weather observations")
        nodes[node["node_id"]] = arrays
    # Match historical training's UTC, single location, variables and m/s units.
    # Thirty inclusive dates; all finish before the local event begins.
    # Preserve surface pressure too for original-code reproduction on the fresh
    # test year. Final training reads pressure_msl exclusively.
    training_channels = ARCHIVE_WEATHER_HOURLY + (",surface_pressure" if '2024' in event_id else "")
    tw = get("training", ARCHIVE_WEATHER_URL,
             {**train_common, "hourly": training_channels, "wind_speed_unit": "ms"})
    ta = get("training", ARCHIVE_AIR_URL, {**train_common, "hourly": "european_aqi"})
    # A UTC request for the preceding date includes local event midnight in BST.
    # Select exactly the preceding 30 local dates, preserving all raw values.
    for raw in (tw, ta):
        indices = [i for i, t in enumerate(raw["hourly"]["time"])
                   if train_begin <= datetime.fromisoformat(t).replace(tzinfo=timezone.utc) < cutoff]
        raw["hourly"] = {k: [v[i] for i in indices] for k, v in raw["hourly"].items()}
    if tw["hourly"]["time"] != ta["hourly"]["time"]:
        raise ValueError("training weather and air hourly axes differ")
    for raw in (tw, ta):
        if len(raw["hourly"]["time"]) != 720 or any(
                len(values) != 720 for values in raw["hourly"].values()):
            raise ValueError("training response does not cover the preceding 720 hours")
    # Retain the raw hourly values, excluding volatile API generation timings.
    training = {"weather": {"hourly": tw["hourly"]}, "air": {"hourly": ta["hourly"]},
                "window": [training_start.isoformat(), training_end.isoformat()],
                "timezone": "UTC", "latitude": ARCHIVE_LAT, "longitude": ARCHIVE_LON}
    pollutants, training["pollutants"] = fetch_pollutants(
        event_id, hours, tw["hourly"]["time"], get,
        {n: a["european_aqi"] for n, a in nodes.items()}, ta["hourly"]["european_aqi"])
    gauges = []
    if event_id.startswith("flood"):
        stations = get("gauges", GAUGE_URL, GAUGE_PARAMS, ea=True)["items"]
        for station in sorted(stations, key=lambda s: s["@id"]):
            measures = sorted(m["@id"] for m in station.get("measures", [])
                              if "rainfall-t-900" in m["@id"])
            if not measures:
                continue
            url = measures[0].replace("http://", "https://") + "/readings.json"
            items = get("gauges", url, {"mineq-date": start, "max-date": "2021-07-13",
                                        "_limit": 200}, ea=True)["items"]
            if not items:
                continue
            if len(items) >= 200:
                raise ValueError("gauge readings may be truncated")
            gauges.append({"label": station["label"], "reference": station.get("stationReference"),
                           "lat": station["lat"], "lon": station["long"],
                           "readings": [{"t_utc": r["dateTime"], "mm": r.get("value"),
                                         "quality": r["quality"]}
                                        for r in sorted(items, key=lambda r: r["dateTime"])]})
    return {"event_id": event_id, "title": title, "timezone": "Europe/London",
            "window": [start, end], "provenance": provenance, "hours": hours,
            "nodes": nodes, "training": training, "gauges": gauges, "pollutants": pollutants,
            "grid_cells": {node["node_id"]: {"latitude": w["latitude"], "longitude": w["longitude"]}
                           for node, w in zip(NODES, weather)}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--event", choices=EVENTS)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--add-pollutants", action="store_true",
                      help="add DAQI pollutant blocks to stored fixtures, changing nothing else")
    args = parser.parse_args()
    different = False
    for event in [args.event] if args.event else EVENTS:
        path = ROOT / "data" / "history" / f"{event}.json"
        if args.add_pollutants:
            stored = json.loads(path.read_text())
            payload = add_pollutants(event, stored)  # validate before touching the file
            temporary = path.with_suffix(".json.tmp")
            temporary.write_text(json_text(payload))
            temporary.replace(path)
            print(f"{event}: added pollutants for {len(payload['pollutants']['hours'])} hours "
                  f"({payload['pollutants']['lead_in_hours']} lead-in) and "
                  f"{len(payload['training']['pollutants']['hourly']['time'])} training hours")
            continue
        payload = fetch_event(event)  # finish/validate before touching any fixture
        if args.check:
            old = json.loads(path.read_text()) if path.exists() else None
            changed = without_retrieved(old) != without_retrieved(payload)
            print(f"{event}: {'DIFFERENT' if changed else 'unchanged'}")
            if changed:
                sys.stdout.writelines(difflib.unified_diff(
                    json_text(without_retrieved(old)).splitlines(keepends=True),
                    json_text(without_retrieved(payload)).splitlines(keepends=True),
                    fromfile=str(path), tofile="refetched"))
            different |= changed
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(".json.tmp")
            temporary.write_text(json_text(payload))
            temporary.replace(path)
            print(f"{event}: wrote {len(payload['hours'])} hours, {len(payload['nodes'])} nodes, "
                  f"{len(payload['gauges'])} gauges to {path.relative_to(ROOT)}")
    return int(different)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ApiUnavailable, ValueError, KeyError, OSError) as exc:
        raise SystemExit(f"History fetch failed; no partial fixture written: {exc}")
