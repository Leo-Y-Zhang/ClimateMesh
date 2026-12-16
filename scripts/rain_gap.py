"""Rain-gap study: measured EA rain gauges against the modelled Open-Meteo grid.

The study was declared before its data were fetched, in
evidence/rain-gap/protocol.json (prose: docs/rain_gap_protocol.md). Every
threshold, model and rule below is read from that file.

    python scripts/rain_gap.py           # offline: committed derived table -> outputs
    python scripts/rain_gap.py --fetch   # download into out/rain-gap-cache/, rebuild, analyse

Contains Environment Agency data (Open Government Licence v3.0).
Weather data by Open-Meteo.com (CC BY 4.0).
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import http.client
import io
import json
import math
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config.nodes import haversine_km
from simulation.replay_io import read_json, write_json

ROOT = Path(__file__).resolve().parent.parent
EVIDENCE = ROOT / "evidence" / "rain-gap"
PROTOCOL_PATH = EVIDENCE / "protocol.json"
DERIVED_PATH = EVIDENCE / "hourly.json.gz"
CACHE = ROOT / "out" / "rain-gap-cache"
UTC = timezone.utc
HOUR = timedelta(hours=1)
QUALITY_CODES = {"Good": "G", "Estimated": "E", "Suspect": "S", "Unchecked": "U"}
STATUS_CODES = ("G", "E", "S", "U", "X", "M")
USER_AGENT = "ClimateMesh-rain-gap/1"
PUTNEY = "Putney Heath"
SHARE_BINS = ((0.0, 0.1, "<10%"), (0.1, 0.25, "10-25%"), (0.25, 0.5, "25-50%"),
              (0.5, 1.0, "50-100%"), (1.0, float("inf"), ">=100%"))
BLUE, VERMILION, INK, MUTED, HAIRLINE = "#0072B2", "#D55E00", "#191919", "#666666", "#e3e3e3"


# --- Time -----------------------------------------------------------------------

def parse_utc(text):
    stamp = datetime.fromisoformat(str(text).strip().replace("Z", "+00:00"))
    return stamp.replace(tzinfo=UTC) if stamp.tzinfo is None else stamp.astimezone(UTC)


def iso_z(stamp):
    return stamp.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def hour_end_for_stamp(stamp):
    """Return (hour end, quarter 0-3): a value stamped T closes the quarter ending at T."""
    if stamp.second or stamp.microsecond or stamp.minute % 15:
        raise ValueError(f"not a quarter-hour stamp: {stamp.isoformat()}")
    if stamp.minute == 0:
        return stamp, 3
    return stamp.replace(minute=0) + HOUR, stamp.minute // 15 - 1


def axis(protocol):
    period = protocol["period"]
    first, hours = parse_utc(period["first_hour_end"]), int(period["hours"])
    if first + (hours - 1) * HOUR != parse_utc(period["last_hour_end"]):
        raise ValueError("protocol period: hours do not match first and last hour ends")
    return first, hours


# --- Measured gauge: 15-minute readings to clock hours ------------------------------

def read_ea_csv(text):
    rows = []
    for row in csv.DictReader(io.StringIO(text)):
        value = (row.get("value") or "").strip()
        rows.append({"dateTime": row["dateTime"], "value": float(value) if value else None,
                     "quality": row.get("quality") or "", "completeness": row.get("completeness") or "",
                     "qcode": row.get("qcode") or ""})
    return rows


def gauge_hours(readings, first_hour_end, hours):
    """Sum four end-stamped quarters into each hour; anything short of four is a gap."""
    slots = [[None, None, None, None] for _ in range(hours)]
    conflict = bytearray(hours)
    counts = dict.fromkeys(("rows", "missing_flag", "completeness_incomplete", "off_quarter",
                            "outside_axis", "identical_repeats", "conflicting_repeats"), 0)
    qcodes = Counter()
    for reading in readings:
        counts["rows"] += 1
        counts["missing_flag"] += reading["quality"] == "Missing"
        counts["completeness_incomplete"] += reading.get("completeness") == "Incomplete"
        if reading.get("qcode"):
            qcodes[reading["qcode"]] += 1
        try:
            end, quarter = hour_end_for_stamp(parse_utc(reading["dateTime"]))
        except ValueError:
            counts["off_quarter"] += 1
            continue
        index = int((end - first_hour_end) // HOUR)
        if not 0 <= index < hours:
            counts["outside_axis"] += 1
            continue
        entry = (reading["value"], reading["quality"])
        previous = slots[index][quarter]
        if previous is None:
            slots[index][quarter] = entry
        elif previous == entry:
            counts["identical_repeats"] += 1
        else:
            counts["conflicting_repeats"] += 1
            conflict[index] = 1
    status, mm = [], []
    for index, quarters in enumerate(slots):
        if conflict[index] or any(q is None or q[0] is None or q[1] == "Missing" for q in quarters):
            status.append("M")
            mm.append(None)
            continue
        flags = {q[1] for q in quarters}
        if flags == {"Good"}:
            code = "G"
        elif not flags <= set(QUALITY_CODES):
            code = "X"
        elif "Suspect" in flags:
            code = "S"
        elif "Unchecked" in flags:
            code = "U"
        else:
            code = "E"
        status.append(code)
        mm.append(round(sum(q[0] for q in quarters), 3))
    counts["qcodes"] = dict(sorted(qcodes.items()))
    return {"status": "".join(status), "mm": mm, "counts": counts}


# --- Modelled grid: one series per grid cell ----------------------------------------

def cell_id(response):
    return f"{float(response['latitude']):.6f},{float(response['longitude']):.6f}"


def grid_series(response, first_hour_end, hours):
    """Values on the padded axis: hours ending first_hour_end - 1 h to the last + 1 h."""
    if response.get("utc_offset_seconds", 0) != 0:
        raise ValueError("grid response is not in GMT")
    values = {}
    for label, value in zip(response["hourly"]["time"], response["hourly"]["precipitation"], strict=True):
        values[parse_utc(label)] = None if value is None else round(float(value), 1)
    start = first_hour_end - HOUR
    return cell_id(response), [values.get(start + k * HOUR) for k in range(hours + 2)]


def assign_cells(responses, first_hour_end, hours):
    """Map each gauge to the cell containing it; gauges sharing a cell must agree exactly."""
    by_gauge, cells = {}, {}
    for key in sorted(responses):
        response = responses[key]
        cell, series = grid_series(response, first_hour_end, hours)
        if cell in cells and cells[cell]["mm"] != series:
            raise ValueError(f"two gauges in the same cell {cell} returned different series")
        cells.setdefault(cell, {"lat": float(response["latitude"]), "lon": float(response["longitude"]),
                                "mm": series})
        by_gauge[key] = cell
    return by_gauge, dict(sorted(cells.items()))


# --- Gauge-hour table and metrics --------------------------------------------------------

def _floats(values):
    return np.array(values, dtype=float)  # None becomes NaN


@dataclass
class Rows:
    """Gauge-hours of one sample, with each model's same-hour and +/-1 h grid values."""
    gauge: np.ndarray
    hour: np.ndarray
    day: np.ndarray
    status: np.ndarray
    gauge_mm: np.ndarray
    grid: dict
    grid_max3: dict
    labels: list
    references: list
    first_hour_end: datetime
    model: str | None = None

    def __len__(self):
        return int(self.gauge_mm.size)

    def select(self, mask, model=None):
        return Rows(self.gauge[mask], self.hour[mask], self.day[mask], self.status[mask],
                    self.gauge_mm[mask], {m: v[mask] for m, v in self.grid.items()},
                    {m: v[mask] for m, v in self.grid_max3.items()}, self.labels, self.references,
                    self.first_hour_end, model or self.model)

    def for_model(self, model):
        return self.select(np.isfinite(self.grid[model]), model)

    def for_models(self, *models, first_hour_end=None):
        mask = np.ones(len(self), dtype=bool)
        for model in models:
            mask &= np.isfinite(self.grid[model])
        if first_hour_end is not None:
            mask &= self.hour >= int((parse_utc(first_hour_end) - self.first_hour_end) // HOUR)
        return self.select(mask, models[0])

    def without_days(self, days):
        excluded = [date.fromisoformat(d).toordinal() for d in days]
        return self.select(~np.isin(self.day, excluded))

    def hour_end(self, i):
        return iso_z(self.first_hour_end + int(self.hour[i]) * HOUR)


def gauge_hour_table(derived, qualities):
    first, hours = parse_utc(derived["axis"]["first_hour_end"]), int(derived["axis"]["hours"])
    codes = [QUALITY_CODES[q] for q in qualities]
    models = sorted(derived["grids"])
    begin = first - HOUR
    day0, offset = begin.date().toordinal(), begin.hour
    parts = {"gauge": [], "hour": [], "status": [], "mm": []}
    grid = {m: [] for m in models}
    grid_max3 = {m: [] for m in models}
    series_cache = {}
    for g_index, gauge in enumerate(derived["gauges"]):
        status = np.array(list(gauge["status"]), dtype="<U1")
        mm = _floats(gauge["mm"])
        keep = np.nonzero(np.isin(status, codes) & np.isfinite(mm))[0]
        parts["gauge"].append(np.full(keep.size, g_index))
        parts["hour"].append(keep)
        parts["status"].append(status[keep])
        parts["mm"].append(mm[keep])
        for model in models:
            cell = gauge.get("cells", {}).get(model)
            if (model, cell) not in series_cache:
                padded = (_floats(derived["grids"][model][cell]["mm"]) if cell is not None
                          else np.full(hours + 2, np.nan))
                same = padded[1:hours + 1]
                series_cache[model, cell] = (same, np.fmax(np.fmax(padded[:hours], same), padded[2:]))
            same, window = series_cache[model, cell]
            grid[model].append(same[keep])
            grid_max3[model].append(window[keep])
    hour = np.concatenate(parts["hour"]) if parts["hour"] else np.array([], dtype=int)
    return Rows(np.concatenate(parts["gauge"]).astype(int), hour.astype(int),
                (day0 + (hour.astype(int) + offset) // 24).astype(int), np.concatenate(parts["status"]),
                np.concatenate(parts["mm"]), {m: np.concatenate(v) for m, v in grid.items()},
                {m: np.concatenate(v) for m, v in grid_max3.items()},
                [g["label"] for g in derived["gauges"]], [g.get("reference") for g in derived["gauges"]],
                first)


def share(k, n):
    return None if n == 0 else round(k / n, 4)


def count(mask):
    k, n = int(np.count_nonzero(mask)), int(mask.size)
    return {"k": k, "share": share(k, n)}


def distribution(values, percentiles, digits):
    names = ["p%d" % p for p in percentiles]
    if values.size == 0:
        return {"n": 0, "mean": None, "min": None, **dict.fromkeys(names), "max": None}
    cut = np.percentile(values, percentiles)
    # fsum is exactly rounded, so the mean cannot differ between CPU architectures.
    return {"n": int(values.size), "mean": round(math.fsum(values.tolist()) / values.size, digits),
            "min": round(float(values.min()), digits),
            **{name: round(float(v), digits) for name, v in zip(names, cut)},
            "max": round(float(values.max()), digits)}


def threshold_summary(rows, threshold, protocol, model=None):
    model = model or rows.model
    metrics = protocol["metrics"]
    low, percentiles = metrics["grid_low_mm"], metrics["distribution"]["percentiles"]
    sel = rows.gauge_mm >= threshold
    gauge, grid, window = rows.gauge_mm[sel], rows.grid[model][sel], rows.grid_max3[model][sel]
    return {"n": int(sel.sum()),
            "clock_hours": int(np.unique(rows.hour[sel]).size),
            "event_days": int(np.unique(rows.day[sel]).size),
            "gauges": int(np.unique(rows.gauge[sel]).size),
            "grid_below_low": count(grid < low),
            "grid_below_low_all_3h": count(window < low),
            "grid_at_or_above_threshold": count(grid >= threshold),
            "distributions": {"gauge_mm": distribution(gauge, percentiles, 3),
                              "grid_mm": distribution(grid, percentiles, 3),
                              "grid_max_3h_mm": distribution(window, percentiles, 3),
                              "ratio": distribution(grid / gauge if gauge.size else gauge, percentiles, 4),
                              "difference_mm": distribution(gauge - grid, percentiles, 3)}}


def contingency(rows, thresholds, model=None):
    model = model or rows.model
    out = {}
    for threshold in thresholds:
        measured, modelled = rows.gauge_mm >= threshold, rows.grid[model] >= threshold
        both = int(np.count_nonzero(measured & modelled))
        gauge_only = int(np.count_nonzero(measured & ~modelled))
        grid_only = int(np.count_nonzero(~measured & modelled))
        out[str(float(threshold))] = {
            "both": both, "gauge_only": gauge_only, "grid_only": grid_only,
            "neither": int(np.count_nonzero(~measured & ~modelled)),
            "hit_rate": share(both, both + gauge_only),
            "frequency_bias": share(both + grid_only, both + gauge_only),
            "false_alarm_ratio": share(grid_only, both + grid_only)}
    return out


def reverse_check(rows, protocol, model=None):
    model = model or rows.model
    spec = protocol["metrics"]["reverse"]
    out = {}
    for threshold in spec["grid_thresholds_mm"]:
        gauge = rows.gauge_mm[rows.grid[model] >= threshold]
        out[str(float(threshold))] = {"n": int(gauge.size),
                                      "gauge_dry": count(gauge <= spec["gauge_dry_mm"]),
                                      "gauge_near_dry": count(gauge < spec["gauge_near_dry_mm"]),
                                      "gauge_below_mirror": count(gauge < spec["gauge_mirror_mm"])}
    return out


def bootstrap_share(flags, days, resamples, seed, interval):
    """Percentile interval for a pooled share, resampling whole event days."""
    flags, days = np.asarray(flags, dtype=bool), np.asarray(days)
    if flags.size == 0:
        return (None, None)
    _, inverse = np.unique(days, return_inverse=True)
    hits = np.bincount(inverse, weights=flags.astype(float))
    totals = np.bincount(inverse).astype(float)
    pick = np.random.default_rng(seed).integers(0, totals.size, size=(int(resamples), totals.size))
    shares = hits[pick].sum(axis=1) / totals[pick].sum(axis=1)
    low, high = np.percentile(shares, [50 * (1 - interval), 50 * (1 + interval)])
    return (round(float(low), 4), round(float(high), 4))


def headline_block(rows, protocol, model):
    metrics = protocol["metrics"]
    threshold, low, boot = metrics["headline"]["threshold_mm"], metrics["grid_low_mm"], metrics["bootstrap"]
    sel = rows.gauge_mm >= threshold
    flags = rows.grid[model][sel] < low
    interval = bootstrap_share(flags, rows.day[sel], boot["resamples"], boot["seed"], boot["interval"])
    k, n = int(flags.sum()), int(sel.sum())
    return {"model": model, "threshold_mm": threshold, "grid_low_mm": low, "n": n, "k": k,
            "share": share(k, n), "interval": list(interval), "interval_level": boot["interval"],
            "event_days": int(np.unique(rows.day[sel]).size), "gauges": int(np.unique(rows.gauge[sel]).size)}


def model_block(rows, protocol, model):
    return {"gauge_hours": len(rows),
            "thresholds": {str(float(t)): threshold_summary(rows, t, protocol, model)
                           for t in protocol["events"]["thresholds_mm"]},
            "contingency": contingency(rows, protocol["metrics"]["contingency"]["thresholds_mm"], model),
            "reverse": reverse_check(rows, protocol, model)}


def event_days(rows, protocol, model):
    threshold, low = protocol["metrics"]["headline"]["threshold_mm"], protocol["metrics"]["grid_low_mm"]
    out = []
    sel = np.nonzero(rows.gauge_mm >= threshold)[0]
    for day in sorted(set(rows.day[sel].tolist())):
        idx = sel[rows.day[sel] == day]
        top = idx[np.argmax(rows.gauge_mm[idx])]
        out.append({"day": date.fromordinal(int(day)).isoformat(), "gauge_hours": int(idx.size),
                    "gauges": int(np.unique(rows.gauge[idx]).size),
                    "grid_below_low": int(np.count_nonzero(rows.grid[model][idx] < low)),
                    "max_gauge_mm": float(rows.gauge_mm[top]), "max_gauge": rows.labels[rows.gauge[top]],
                    "max_hour_end": rows.hour_end(top), "grid_mm_at_max": float(rows.grid[model][top])})
    return out


def per_gauge(derived, good, protocol, model):
    low = protocol["metrics"]["grid_low_mm"]
    size = len(derived["gauges"])
    valid = np.isfinite(good.grid[model])
    without_grid = np.bincount(good.gauge[~valid], minlength=size)
    events = {}
    for threshold in protocol["events"]["thresholds_mm"]:
        sel = valid & (good.gauge_mm >= threshold)
        events[str(float(threshold))] = (np.bincount(good.gauge[sel], minlength=size),
                                         np.bincount(good.gauge[sel & (good.grid[model] < low)], minlength=size))
    table = []
    for index, gauge in enumerate(derived["gauges"]):
        statuses = Counter(gauge["status"])
        table.append({"label": gauge["label"], "reference": gauge.get("reference"),
                      "distance_km": gauge.get("distance_km"),
                      "hours": {code: statuses.get(code, 0) for code in STATUS_CODES},
                      "good_hours_without_grid": int(without_grid[index]),
                      "events": {t: {"n": int(n[index]), "grid_below_low": int(k[index])}
                                 for t, (n, k) in events.items()}})
    return table


def putney_block(anyq, good, protocol, model, day):
    if PUTNEY not in anyq.labels:
        return None
    index = anyq.labels.index(PUTNEY)
    ordinal = date.fromisoformat(day).toordinal()
    smallest = min(protocol["events"]["thresholds_mm"])
    rows = anyq.select((anyq.gauge == index) & (anyq.day == ordinal) & (anyq.gauge_mm >= smallest))
    hours = [{"hour_end": rows.hour_end(i), "status": str(rows.status[i]),
              "gauge_mm": float(rows.gauge_mm[i]),
              "grid_mm": None if not np.isfinite(rows.grid[model][i]) else float(rows.grid[model][i]),
              "grid_max_3h_mm": (None if not np.isfinite(rows.grid_max3[model][i])
                                 else float(rows.grid_max3[model][i]))} for i in range(len(rows))]
    threshold = protocol["metrics"]["headline"]["threshold_mm"]
    events = good.for_model(model)
    events = events.select(events.gauge_mm >= threshold)
    ratios = events.grid[model] / events.gauge_mm
    mine = (events.gauge == index) & (events.day == ordinal)
    rank = None
    if mine.any():
        top = np.nonzero(mine)[0][np.argmax(events.gauge_mm[mine])]
        rank = {"hour_end": events.hour_end(top), "ratio": round(float(ratios[top]), 4),
                "share_of_events_with_ratio_at_or_below": share(int(np.count_nonzero(ratios <= ratios[top])),
                                                                ratios.size)}
    return {"gauge": PUTNEY, "day": day, "hours": hours, "rank_among_headline_events": rank}


def coverage(derived, good, protocol):
    statuses = Counter()
    readings = Counter()
    qcodes = Counter()
    for gauge in derived["gauges"]:
        statuses.update(gauge["status"])
        counts = dict(gauge.get("counts", {}))
        qcodes.update(counts.pop("qcodes", {}))
        readings.update(counts)
    return {"gauge_hours": sum(statuses.values()),
            "status": {code: statuses.get(code, 0) for code in STATUS_CODES},
            "primary_gauge_hours_with_grid": {m: int(np.count_nonzero(np.isfinite(v)))
                                              for m, v in sorted(good.grid.items())},
            "cells": {m: len(cells) for m, cells in sorted(derived["grids"].items())},
            "readings": dict(sorted(readings.items())), "qcodes": dict(sorted(qcodes.items()))}


def analyse(derived, protocol, protocol_sha):
    """Every metric in the protocol, from the derived hourly table; no network."""
    primary = protocol["grid"]["primary"]["id"]
    secondary = protocol["grid"]["secondary"]
    sensitivity = {s["id"]: s for s in protocol["sensitivity"]}
    motivating = sensitivity["without-2021-07-12"]["exclude_event_days"]
    primary_flags = protocol["gauge_data"]["quality_primary"]
    anyq = gauge_hour_table(derived, protocol["gauge_data"]["quality_sensitivity"])
    if set(primary_flags) <= set(protocol["gauge_data"]["quality_sensitivity"]):
        good = anyq.select(np.isin(anyq.status, [QUALITY_CODES[q] for q in primary_flags]))
    else:
        good = gauge_hour_table(derived, primary_flags)
    good_primary = good.for_model(primary)
    any_primary = anyq.for_model(primary)
    without = good_primary.without_days(motivating)
    both = good.for_models(secondary["id"], primary, first_hour_end=secondary["first_hour_end"])
    blocks = model_block(good_primary, protocol, primary)
    summary = {
        "protocol": {"path": "evidence/rain-gap/protocol.json", "sha256": protocol_sha,
                     "version": protocol["version"], "declared": protocol["declared"]},
        "data": {"first_hour_end": protocol["period"]["first_hour_end"],
                 "last_hour_end": protocol["period"]["last_hour_end"],
                 "hours": int(derived["axis"]["hours"]), "gauges": len(derived["gauges"]),
                 "coverage": coverage(derived, good, protocol),
                 "station_list_check": derived.get("station_list_check"),
                 "sources": derived.get("sources"), "deviations": derived.get("deviations", [])},
        "headline": headline_block(good_primary, protocol, primary),
        "primary": {primary: blocks},
        "sensitivity": {
            "quality": {"headline": headline_block(any_primary, protocol, primary),
                        primary: model_block(any_primary, protocol, primary)},
            "without-2021-07-12": {"excluded_days": motivating,
                                   "headline": headline_block(without, protocol, primary),
                                   primary: {"gauge_hours": len(without), "thresholds": {
                                       str(float(t)): threshold_summary(without, t, protocol, primary)
                                       for t in protocol["events"]["thresholds_mm"]}}},
            "timing": {t: block["grid_below_low_all_3h"] for t, block in blocks["thresholds"].items()},
            secondary["id"]: {"first_hour_end": secondary["first_hour_end"],
                              "headline": {m: headline_block(both, protocol, m) for m in (secondary["id"], primary)},
                              **{m: model_block(both, protocol, m) for m in (secondary["id"], primary)}}},
        "event_days": event_days(good_primary, protocol, primary),
        "per_gauge": per_gauge(derived, good, protocol, primary),
        "putney": putney_block(anyq, good, protocol, primary, motivating[0]),
    }
    smallest = min(protocol["events"]["thresholds_mm"])
    events = any_primary.select(any_primary.gauge_mm >= smallest)
    return summary, event_rows(events, derived, primary, secondary["id"])


def event_rows(rows, derived, primary, secondary):
    def value(table, model, i):
        if model not in table or not np.isfinite(table[model][i]):
            return None
        return round(float(table[model][i]), 1)

    out = []
    for i in range(len(rows)):
        gauge = derived["gauges"][int(rows.gauge[i])]
        g_mm = float(rows.gauge_mm[i])
        entry = {"hour_end_utc": rows.hour_end(i),
                 "event_day_utc": date.fromordinal(int(rows.day[i])).isoformat(),
                 "gauge": gauge["label"], "reference": gauge.get("reference") or "",
                 "status": str(rows.status[i]), "primary_sample": int(rows.status[i] == "G"),
                 "gauge_mm": g_mm}
        for model in (primary, secondary):
            same = value(rows.grid, model, i)
            entry[f"{model}_mm"] = same
            entry[f"{model}_max_3h_mm"] = value(rows.grid_max3, model, i)
            entry[f"{model}_share_of_gauge"] = None if same is None else round(same / g_mm, 4)
            entry[f"{model}_cell"] = gauge.get("cells", {}).get(model) or ""
        out.append(entry)
    out.sort(key=lambda r: (r["hour_end_utc"], r["gauge"]))
    return out


def events_csv(events):
    if not events:
        return ""
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(events[0]), lineterminator="\n")
    writer.writeheader()
    for row in events:
        writer.writerow({k: "" if v is None else v for k, v in row.items()})
    return buffer.getvalue()


# --- Report ---------------------------------------------------------------------------

def pct(block):
    return "n/a" if block["share"] is None else f"{100 * block['share']:.1f}%"


def kn(block, n):
    return f"{block['k']} of {n} ({pct(block)})"


def num(value, digits=1):
    return "n/a" if value is None else f"{value:.{digits}f}"


def interval_text(headline):
    low, high = headline["interval"]
    if low is None:
        return "no interval (no events)"
    return f"{100 * low:.1f}% to {100 * high:.1f}%"


def by_threshold(mapping):
    return sorted(mapping.items(), key=lambda item: float(item[0]))


def threshold_table(block, low):
    lines = ["| Measured gauge | Gauge-hours | Event days | Gauges | Grid < %g mm, same hour | "
             "Grid < %g mm, every hour T-1 h to T+1 h | Grid >= same threshold | Median gauge mm | "
             "Median grid mm | Median grid share of gauge |" % (low, low),
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for threshold, t in by_threshold(block["thresholds"]):
        d = t["distributions"]
        ratio = d["ratio"]["p50"]
        median_share = "n/a" if ratio is None else f"{100 * ratio:.1f}%"
        lines.append(f"| >= {float(threshold):g} mm | {t['n']} | {t['event_days']} | {t['gauges']} | "
                     f"{kn(t['grid_below_low'], t['n'])} | {kn(t['grid_below_low_all_3h'], t['n'])} | "
                     f"{kn(t['grid_at_or_above_threshold'], t['n'])} | {num(d['gauge_mm']['p50'])} | "
                     f"{num(d['grid_mm']['p50'])} | {median_share} |")
    return lines


def distribution_table(block):
    names = (("gauge_mm", "Measured gauge (mm)", 1), ("grid_mm", "Modelled grid (mm)", 1),
             ("grid_max_3h_mm", "Largest grid hour, T-1 h to T+1 h (mm)", 1),
             ("ratio", "Grid as share of gauge", 3), ("difference_mm", "Gauge minus grid (mm)", 1))
    lines = ["| Gauge-hours | Quantity | Mean | Min | P10 | P25 | Median | P75 | P90 | Max |",
             "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for threshold, t in by_threshold(block["thresholds"]):
        for key, label, digits in names:
            d = t["distributions"][key]
            lines.append(f"| >= {float(threshold):g} mm (n = {d['n']}) | {label} | "
                         + " | ".join(num(d[s], digits) for s in ("mean", "min", "p10", "p25", "p50", "p75", "p90", "max"))
                         + " |")
    return lines


def contingency_table(block):
    lines = ["| Threshold T | Both >= T | Gauge only | Grid only | Neither | Hit rate | Frequency bias | False-alarm ratio |",
             "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for threshold, c in by_threshold(block["contingency"]):
        lines.append(f"| {float(threshold):g} mm | {c['both']} | {c['gauge_only']} | {c['grid_only']} | "
                     f"{c['neither']} | {num(c['hit_rate'], 3)} | {num(c['frequency_bias'], 3)} | "
                     f"{num(c['false_alarm_ratio'], 3)} |")
    return lines


def reverse_table(block, protocol):
    spec = protocol["metrics"]["reverse"]
    lines = ["| Modelled grid | Gauge-hours | Gauge recorded 0 mm | Gauge < %g mm | Gauge < %g mm |"
             % (spec["gauge_near_dry_mm"], spec["gauge_mirror_mm"]),
             "|---|---:|---:|---:|---:|"]
    for threshold, r in by_threshold(block["reverse"]):
        lines.append(f"| >= {float(threshold):g} mm | {r['n']} | {kn(r['gauge_dry'], r['n'])} | "
                     f"{kn(r['gauge_near_dry'], r['n'])} | {kn(r['gauge_below_mirror'], r['n'])} |")
    return lines


def render_report(summary, protocol=None):
    protocol = protocol or json.loads(PROTOCOL_PATH.read_text(encoding="utf-8"))
    primary = protocol["grid"]["primary"]
    secondary = protocol["grid"]["secondary"]
    head = summary["headline"]
    low = head["grid_low_mm"]
    data = summary["data"]
    cov = data["coverage"]
    block = summary["primary"][primary["id"]]
    sens = summary["sensitivity"]
    lines = [
        "# Rain-gap study: measured gauge against modelled grid",
        "",
        "Generated by `python scripts/rain_gap.py` from the derived table "
        "[`hourly.json.gz`](hourly.json.gz) under the protocol declared in advance "
        f"([`protocol.json`](protocol.json), sha256 `{summary['protocol']['sha256'][:16]}...`; "
        "prose in [`docs/rain_gap_protocol.md`](../../docs/rain_gap_protocol.md)). "
        "**Measured gauge** = an Environment Agency rain gauge, summed from four 15-minute "
        f"readings into a clock hour (UTC). **Modelled grid** = {primary['name']} hourly "
        "precipitation for the grid cell containing the gauge (Open-Meteo).",
        "",
        "## Headline",
        "",
        f"Of **{head['n']}** gauge-hours in which a gauge measured at least **{head['threshold_mm']:g} mm** "
        f"(all four readings Good; {head['gauges']} gauges, {head['event_days']} event days), the modelled "
        f"grid showed less than **{low:g} mm** in the same hour in **{head['k']}** "
        f"(**{pct(head)}**; {100 * head['interval_level']:.0f}% interval from resampling event days: "
        f"{interval_text(head)}).",
        "",
        f"Period: hours ending {data['first_hour_end']} to {data['last_hour_end']} "
        f"({data['hours']} hours) at {data['gauges']} gauges within "
        f"{protocol['gauges']['radius_km']:g} km of central London.",
        "",
        f"## By threshold ({primary['name']}, primary sample)",
        "",
        *threshold_table(block, low),
        "",
        "Grid share of gauge = modelled grid mm / measured gauge mm in the same hour.",
        "",
        "### Distributions",
        "",
        *distribution_table(block),
        "",
        "## Two-sided checks",
        "",
        f"Every primary-sample gauge-hour with a grid value ({block['gauge_hours']}), "
        "classified at each threshold:",
        "",
        *contingency_table(block),
        "",
        "Hit rate = both / gauge >= T. Frequency bias = grid >= T / gauge >= T (below 1: the grid "
        "reaches the threshold less often than the gauges do). False-alarm ratio = grid only / grid >= T.",
        "",
        "Reverse check: when the modelled grid showed heavy rain, what did the gauge measure?",
        "",
        *reverse_table(block, protocol),
        "",
        "## Sensitivity analyses",
        "",
        "### Any documented quality flag (Good, Estimated, Suspect, Unchecked)",
        "",
        f"Headline under this rule: {kn(sens['quality']['headline'], sens['quality']['headline']['n'])}, "
        f"interval {interval_text(sens['quality']['headline'])}.",
        "",
        *threshold_table(sens["quality"][primary["id"]], low),
        "",
        *reverse_table(sens["quality"][primary["id"]], protocol),
        "",
        f"### Without {', '.join(sens['without-2021-07-12']['excluded_days'])} (the day that motivated the study)",
        "",
        f"Headline: {kn(sens['without-2021-07-12']['headline'], sens['without-2021-07-12']['headline']['n'])}, "
        f"interval {interval_text(sens['without-2021-07-12']['headline'])}.",
        "",
        *threshold_table(sens["without-2021-07-12"][primary["id"]], low),
        "",
        "### Timing: grid below the line in the hour before, the hour itself and the hour after",
        "",
        "| Measured gauge | Grid < %g mm in all three hours |" % low,
        "|---|---:|",
        *[f"| >= {float(t):g} mm | {kn(c, block['thresholds'][t]['n'])} |" for t, c in by_threshold(sens["timing"])],
        "",
        f"### {secondary['name']} (from {secondary['first_hour_end']}), against {primary['name']} on the same gauge-hours",
        "",
    ]
    ukv = sens[secondary["id"]]
    for model, name in ((secondary["id"], secondary["name"]), (primary["id"], primary["name"])):
        h = ukv["headline"][model]
        lines += [f"**{name}**: headline {kn(h, h['n'])}, interval {interval_text(h)}.", "",
                  *threshold_table(ukv[model], low), "", *contingency_table(ukv[model]), "",
                  *reverse_table(ukv[model], protocol), ""]
    putney = summary["putney"]
    lines += ["## Putney Heath on 12 July 2021", ""]
    if putney and putney["hours"]:
        lines += ["| Hour ending (UTC) | Quality | Measured gauge mm | Modelled grid mm | Largest grid hour, T-1 h to T+1 h |",
                  "|---|---|---:|---:|---:|"]
        lines += [f"| {h['hour_end']} | {h['status']} | {num(h['gauge_mm'], 2)} | {num(h['grid_mm'])} | "
                  f"{num(h['grid_max_3h_mm'])} |" for h in putney["hours"]]
        rank = putney["rank_among_headline_events"]
        if rank:
            at_or_below = pct({"share": rank["share_of_events_with_ratio_at_or_below"]})
            lines += ["", f"Its largest primary-sample hour ({rank['hour_end']}) has a grid share of "
                      f"{100 * rank['ratio']:.1f}%; {at_or_below} of all headline gauge-hours have a "
                      "share at or below that."]
    else:
        lines += ["No Putney Heath gauge-hour reached the smallest threshold that day under this protocol."]
    lines += ["", f"## Event days (at least {head['threshold_mm']:g} mm, primary sample)", "",
              "| Day (UTC) | Gauge-hours | Gauges | Grid < %g mm | Wettest gauge-hour | Hour ending | Grid mm then |" % low,
              "|---|---:|---:|---:|---|---|---:|"]
    lines += [f"| {d['day']} | {d['gauge_hours']} | {d['gauges']} | {d['grid_below_low']} | "
              f"{d['max_gauge']} {num(d['max_gauge_mm'], 2)} mm | {d['max_hour_end']} | {num(d['grid_mm_at_max'])} |"
              for d in summary["event_days"]]
    thresholds = list(block["thresholds"])
    lines += ["", "## Per gauge", "",
              "Hours by status over the whole period: G all Good, E/S/U complete with an Estimated, "
              "Suspect or Unchecked reading, X an undocumented flag, M a gap (fewer than four usable readings). "
              f"Events are primary-sample gauge-hours; 'grid low' counts those with grid < {low:g} mm.", "",
              "| Gauge | Ref | km | G | E | S | U | X | M | " + " | ".join(
                  f">= {float(t):g} mm (grid low)" for t in thresholds) + " |",
              "|---|---|---:|---:|---:|---:|---:|---:|---:|" + "---:|" * len(thresholds)]
    for g in summary["per_gauge"]:
        lines.append(f"| {g['label']} | {g['reference'] or '-'} | {num(g['distance_km'])} | "
                     + " | ".join(str(g["hours"][c]) for c in STATUS_CODES) + " | "
                     + " | ".join(f"{g['events'][t]['n']} ({g['events'][t]['grid_below_low']})" for t in thresholds)
                     + " |")
    readings = cov["readings"]
    lines += ["", "## Data and coverage", "",
              f"- Gauge-hours: {cov['gauge_hours']}; by status "
              + ", ".join(f"{c} {cov['status'][c]}" for c in STATUS_CODES) + ".",
              "- Primary gauge-hours with a grid value: "
              + ", ".join(f"{m} {n}" for m, n in cov["primary_gauge_hours_with_grid"].items()) + ".",
              "- Grid cells: " + ", ".join(f"{m} {n}" for m, n in cov["cells"].items()) + ".",
              "- Readings: " + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in readings.items()) + ". "
              "Readings outside the axis are each gauge's 2021-01-01 00:00 reading, which closes the last "
              "hour of 2020, and the rest of 1 January 2026, requested only for its 00:00 reading.",
              "- Quality codes (qcode): " + (", ".join(f"{k} {v}" for k, v in cov["qcodes"].items()) or "none") + ".",
              ""]
    check = data.get("station_list_check")
    if check:
        lines += [f"- Station list at fetch time: {check['live_in_rule']} stations meet the rule; "
                  f"frozen list {check['frozen']}; not in the live list: "
                  f"{', '.join(check['frozen_not_live']) or 'none'}; new in the live list: "
                  f"{', '.join(check['live_not_frozen']) or 'none'}.", ""]
    for name, source in (data.get("sources") or {}).items():
        lines.append(f"- {name}: {source['files']} cached responses retrieved "
                     f"{source['first_retrieved_utc']} to {source['last_retrieved_utc']}.")
    lines += ["", "## Deviations from the protocol", ""]
    lines += [f"- {d}" for d in data["deviations"]] or ["None."]
    lines += ["", "## Figures", "",
              "![Measured gauge against modelled grid](figures/gauge-vs-grid.png)", "",
              "![Grid as a share of gauge](figures/grid-share.png)", "",
              "## Sources and licences", "",
              "- Contains Environment Agency data, Open Government Licence v3.0 (EA Hydrology API, "
              "15-minute rainfall totals).",
              f"- Weather data by Open-Meteo.com, CC BY 4.0 ({primary['name']}: archive API, "
              f"`models={primary['params']['models']}`; {secondary['name']}: historical-forecast API, "
              f"`models={secondary['params']['models']}`).",
              "", "Reproduce offline: `python scripts/rain_gap.py`. Re-download: "
              "`python scripts/rain_gap.py --fetch` (raw files go to the git-ignored `out/rain-gap-cache/`).", ""]
    return "\n".join(lines)


# --- Figures --------------------------------------------------------------------------

def _style(ax):
    ax.set_facecolor("white")
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color("#bdbdbd")
        ax.spines[side].set_linewidth(0.6)
    ax.tick_params(colors=MUTED, labelsize=8, width=0.6, color="#bdbdbd")
    ax.grid(True, which="major", color=HAIRLINE, linewidth=0.5)
    ax.set_axisbelow(True)


def write_figures(summary, events, out_dir, protocol):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import FixedLocator, NullLocator

    primary = protocol["grid"]["primary"]
    model = primary["id"]
    low = protocol["metrics"]["grid_low_mm"]
    thresholds = protocol["events"]["thresholds_mm"]
    rows = [r for r in events if r["primary_sample"] and r[f"{model}_mm"] is not None]
    footer = ("Contains Environment Agency data (OGL v3.0). Weather data by Open-Meteo.com (CC BY 4.0), "
              f"{primary['name']}.\nPrimary sample: hours whose four 15-minute gauge readings are all Good.")
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []

    # Figure 1: measured gauge against modelled grid.
    floor = 0.05
    fig, ax = plt.subplots(figsize=(7.6, 5.6))
    _style(ax)
    x = np.array([r["gauge_mm"] for r in rows])
    y = np.array([max(r[f"{model}_mm"], floor) for r in rows])
    top = max(60.0, float(x.max()) * 1.15 if x.size else 60.0)
    putney = np.array([r["gauge"] == PUTNEY and r["event_day_utc"] == summary["putney"]["day"]
                       for r in rows]) if summary.get("putney") and rows else np.zeros(len(rows), bool)
    ax.plot([floor, top], [floor, top], color=MUTED, linewidth=0.9, zorder=1)
    ax.text(top / 1.04, top / 1.9, "1:1 line\n(grid = gauge)", color=MUTED, fontsize=8, ha="right", va="top")
    ax.axhline(low, color=MUTED, linewidth=0.9, linestyle=(0, (4, 3)), zorder=1)
    ax.text(top / 1.03, low * 1.08, f"grid {low:g} mm", color=MUTED, fontsize=8, ha="right", va="bottom")
    for threshold in thresholds[1:]:
        ax.axvline(threshold, color=MUTED, linewidth=0.9, linestyle=(0, (4, 3)), zorder=1)
        ax.text(threshold * 1.02, top / 1.05, f"{threshold:g} mm", color=MUTED, fontsize=8, ha="left", va="top")
    ax.scatter(x[~putney], y[~putney], s=26, color=BLUE, edgecolors="white", linewidths=0.6, zorder=3)
    if putney.any():
        ax.scatter(x[putney], y[putney], s=42, color=VERMILION, edgecolors="white", linewidths=0.7, zorder=4)
        top_putney = int(np.argmax(np.where(putney, x, -1)))
        ax.annotate(f"{PUTNEY}, {summary['putney']['day']}", (x[top_putney], y[top_putney]),
                    xytext=(-8, 10), textcoords="offset points", ha="right", va="bottom", fontsize=8, color=INK)
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_xlim(min(thresholds) * 0.92, top)
    ax.set_ylim(floor * 0.8, top)
    ax.xaxis.set_major_locator(FixedLocator([10, 20, 30, 50, 100]))
    ax.xaxis.set_minor_locator(NullLocator())
    ax.set_xticklabels(["10", "20", "30", "50", "100"])
    ticks = [floor, 0.1, 1, 5, 10, 30, 100]
    ax.yaxis.set_major_locator(FixedLocator(ticks))
    ax.yaxis.set_minor_locator(NullLocator())
    ax.set_yticklabels(["0", "0.1", "1", "5", "10", "30", "100"])
    ax.set_xlabel("Measured gauge, mm in the clock hour (log scale)", color=INK, fontsize=9)
    ax.set_ylabel("Modelled grid, mm in the same hour\n(log scale; 0 mm plotted on the bottom line)",
                  color=INK, fontsize=9)
    head = summary["headline"]
    years = (f"{(parse_utc(summary['data']['first_hour_end']) - HOUR).year}-"
             f"{(parse_utc(summary['data']['last_hour_end']) - HOUR).year}")
    contributing = len({r["gauge"] for r in rows})
    ax.set_title(f"Hours when a gauge measured at least {min(thresholds):g} mm: what the grid cell showed",
                 color=INK, fontsize=11, loc="left", pad=34)
    ax.text(0, 1.02, f"Each dot is one gauge in one clock hour: {len(rows)} gauge-hours at {contributing} of the "
            f"{summary['data']['gauges']} EA gauges, {years}.\nAt >= {head['threshold_mm']:g} mm the grid "
            f"showed < {low:g} mm in {head['k']} of {head['n']} gauge-hours ({pct(head)}).",
            transform=ax.transAxes, color=MUTED, fontsize=8.5, va="bottom")
    fig.text(0.01, 0.01, footer, color=MUTED, fontsize=6.5)
    fig.tight_layout(rect=(0, 0.05, 1, 1))
    path = out_dir / "gauge-vs-grid.png"
    fig.savefig(path, dpi=200, facecolor="white", metadata={"Software": None})
    plt.close(fig)
    paths.append(path)

    # Figure 2: grid as a share of gauge, one panel per threshold.
    fig, axes = plt.subplots(1, len(thresholds), figsize=(10.5, 4.2), sharey=True)
    axes = np.atleast_1d(axes)
    labels = [b[2] for b in SHARE_BINS]
    for ax, threshold in zip(axes, thresholds):
        _style(ax)
        ax.grid(True, axis="y", color=HAIRLINE, linewidth=0.5)
        ax.grid(False, axis="x")
        shares = np.array([r[f"{model}_mm"] / r["gauge_mm"] for r in rows if r["gauge_mm"] >= threshold])
        counts = [int(np.count_nonzero((shares >= lo) & (shares < hi))) for lo, hi, _ in SHARE_BINS]
        n = int(shares.size)
        heights = [100 * c / n if n else 0 for c in counts]
        bars = ax.bar(range(len(labels)), heights, width=0.72, color=BLUE, edgecolor="white", linewidth=1.5)
        for bar, height, c in zip(bars, heights, counts):
            ax.text(bar.get_x() + bar.get_width() / 2, height + 1.5, f"{height:.0f}%\n({c})" if c else "0",
                    ha="center", va="bottom", fontsize=7.5, color=INK if c else MUTED)
        ax.set_xticks(range(len(labels)))
        ax.set_xticklabels(labels, rotation=0, fontsize=8)
        ax.set_title(f"Gauge >= {threshold:g} mm (n = {n})", color=INK, fontsize=9.5, loc="left")
        ax.set_ylim(0, 115)
        ax.set_xlabel("Grid as a share of the measured gauge, same hour", color=INK, fontsize=8)
    axes[0].set_ylabel("Share of gauge-hours (%)", color=INK, fontsize=9)
    fig.suptitle("How much of the measured hourly rain the modelled grid cell showed", color=INK,
                 fontsize=11.5, x=0.01, ha="left")
    fig.text(0.01, 0.01, footer, color=MUTED, fontsize=6.5)
    fig.tight_layout(rect=(0, 0.06, 1, 0.97))
    path = out_dir / "grid-share.png"
    fig.savefig(path, dpi=200, facecolor="white", metadata={"Software": None})
    plt.close(fig)
    paths.append(path)
    return paths


# --- Fetching (network; only with --fetch) ----------------------------------------------

def http_get(url, params, *, attempts=4, timeout=300, pause=1.0):
    full = url + ("?" + urllib.parse.urlencode(params) if params else "")
    for attempt in range(attempts):
        try:
            request = urllib.request.Request(full, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"})
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = response.read()
                if response.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
            time.sleep(pause)
            return full, body
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
            retryable = not isinstance(exc, urllib.error.HTTPError) or exc.code >= 500 or exc.code == 429
            if not retryable or attempt == attempts - 1:
                raise
            wait = 10 * 3 ** attempt
            print(f"    retry {attempt + 1} in {wait}s: {exc}", flush=True)
            time.sleep(wait)
    raise RuntimeError("unreachable")


def _write_gz(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("wb") as stream, gzip.GzipFile(filename="", mode="wb", fileobj=stream, mtime=0) as zipped:
        zipped.write(data)
    temporary.replace(path)


def _log(cache, relative, url):
    log_path = cache / "retrieval-log.json"
    log = json.loads(log_path.read_text(encoding="utf-8")) if log_path.exists() else {}
    log[relative] = {"url": url, "retrieved_utc": iso_z(datetime.now(UTC))}
    log_path.write_text(json.dumps(log, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def station_rule(protocol, station_list):
    spec = protocol["gauges"]
    chosen = []
    for station in station_list["items"]:
        measures = [m["@id"] for m in station.get("measures", []) if m["@id"].endswith(spec["measure_suffix"])]
        if measures and haversine_km(spec["centre"]["lat"], spec["centre"]["lon"],
                                     station["lat"], station["long"]) <= spec["radius_km"]:
            chosen.append(station)
    return chosen


def ea_requests(protocol):
    first, hours = axis(protocol)
    last = first + (hours - 1) * HOUR
    years = range((first - HOUR).year, (last - HOUR).year + 1)
    base = protocol["gauges"]["measure_base_url"]
    for station in protocol["gauges"]["stations"]:
        for year in years:
            until = f"{year + 1}-01-01" if year != years[-1] else (last.date() + timedelta(days=1)).isoformat()
            yield (station, year, base + station["measure"] + "/readings.csv",
                   {"mineq-date": f"{year}-01-01", "max-date": until, "_limit": 100000})


def fetch_all(protocol, cache=CACHE):
    """Download every raw file the protocol needs that is not cached yet."""
    cache.mkdir(parents=True, exist_ok=True)
    url = protocol["gauges"]["station_list_url"]
    full, body = http_get(url, None)
    _write_gz(cache / "ea" / "stations.json.gz", body)
    _log(cache, "ea/stations.json.gz", full)
    live = station_rule(protocol, json.loads(body))
    frozen = {s["station_guid"]: s["label"] for s in protocol["gauges"]["stations"]}
    live_ids = {s["notation"]: s["label"] for s in live}
    check = {"live_in_rule": len(live_ids), "frozen": len(frozen),
             "frozen_not_live": sorted(frozen[k] for k in frozen.keys() - live_ids.keys()),
             "live_not_frozen": sorted(live_ids[k] for k in live_ids.keys() - frozen.keys())}
    print(f"station list: {check}", flush=True)
    jobs = list(ea_requests(protocol))
    for number, (station, year, endpoint, params) in enumerate(jobs, 1):
        relative = f"ea/{station['station_guid']}/{year}.csv.gz"
        if (cache / relative).exists():
            continue
        started = time.monotonic()
        full, body = http_get(endpoint, params)
        text = body.decode("utf-8")
        rows = text.count("\n") - 1
        if rows >= params["_limit"]:
            raise ValueError(f"{full} returned {rows} rows: possibly truncated")
        _write_gz(cache / relative, body)
        _log(cache, relative, full)
        print(f"[ea {number}/{len(jobs)}] {station['label']} {year}: {rows} rows, "
              f"{time.monotonic() - started:.1f}s", flush=True)
    for spec in (protocol["grid"]["primary"], protocol["grid"]["secondary"]):
        for number, station in enumerate(protocol["gauges"]["stations"], 1):
            relative = f"open-meteo/{spec['id']}/{station['station_guid']}.json.gz"
            if (cache / relative).exists():
                continue
            params = {"latitude": station["lat"], "longitude": station["lon"], **spec["params"]}
            full, body = http_get(spec["url"], params, pause=2.0)
            payload = json.loads(body)
            if payload.get("error") or "hourly" not in payload:
                raise ValueError(f"{full}: {payload.get('reason', 'no hourly data')}")
            _write_gz(cache / relative, body)
            _log(cache, relative, full)
            print(f"[{spec['id']} {number}/{len(protocol['gauges']['stations'])}] {station['label']}: "
                  f"cell {cell_id(payload)}", flush=True)
    return check


def build_derived(protocol, protocol_sha, cache=CACHE, station_check=None):
    first, hours = axis(protocol)
    gauges = []
    years = sorted({year for _, year, _, _ in ea_requests(protocol)})
    for station in protocol["gauges"]["stations"]:
        readings = []
        for year in years:
            text = gzip.decompress((cache / "ea" / station["station_guid"] / f"{year}.csv.gz").read_bytes())
            readings += read_ea_csv(text.decode("utf-8"))
        result = gauge_hours(readings, first, hours)
        gauges.append({"label": station["label"], "reference": station["reference"],
                       "station_guid": station["station_guid"], "lat": station["lat"], "lon": station["lon"],
                       "distance_km": station["distance_km"], "status": result["status"], "mm": result["mm"],
                       "counts": result["counts"], "cells": {}})
        print(f"derived {station['label']}: " + ", ".join(
            f"{c} {result['status'].count(c)}" for c in STATUS_CODES), flush=True)
    grids = {}
    for spec in (protocol["grid"]["primary"], protocol["grid"]["secondary"]):
        responses = {g["station_guid"]: read_json(cache / "open-meteo" / spec["id"] / f"{g['station_guid']}.json.gz")
                     for g in gauges}
        by_gauge, cells = assign_cells(responses, first, hours)
        for gauge in gauges:
            gauge["cells"][spec["id"]] = by_gauge[gauge["station_guid"]]
        grids[spec["id"]] = cells
    log_path = cache / "retrieval-log.json"
    log = json.loads(log_path.read_text(encoding="utf-8")) if log_path.exists() else {}
    sources = {}
    for name, prefix in (("EA Hydrology 15-minute rainfall", "ea/"),
                         (protocol["grid"]["primary"]["name"], f"open-meteo/{protocol['grid']['primary']['id']}/"),
                         (protocol["grid"]["secondary"]["name"], f"open-meteo/{protocol['grid']['secondary']['id']}/")):
        stamps = sorted(v["retrieved_utc"] for k, v in log.items() if k.startswith(prefix))
        if stamps:
            sources[name] = {"files": len(stamps), "first_retrieved_utc": stamps[0], "last_retrieved_utc": stamps[-1]}
    deviations = []
    if station_check and (station_check["frozen_not_live"] or station_check["live_not_frozen"]):
        deviations.append("The live station list differs from the frozen list (see the station list check); "
                          "the frozen list was used, as the protocol requires.")
    return {"protocol_sha256": protocol_sha,
            "axis": {"first_hour_end": iso_z(first), "hours": hours},
            "gauges": gauges, "grids": grids, "station_list_check": station_check,
            "sources": sources, "deviations": deviations}


# --- Files ----------------------------------------------------------------------------

def load_protocol(path=PROTOCOL_PATH):
    raw = Path(path).read_bytes()
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def read_derived(path=DERIVED_PATH):
    return read_json(path)


def json_text(payload):
    return json.dumps(payload, indent=1, sort_keys=True, allow_nan=False) + "\n"


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_manifest(out_dir, cache=None):
    """Hash the committed files; re-hash the raw cache only after a fetch, else keep the record."""
    path = out_dir / "sha256.json"
    previous = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    files = {p.relative_to(out_dir).as_posix(): sha256_file(p) for p in sorted(out_dir.rglob("*"))
             if p.is_file() and p.name != "sha256.json"}
    raw = previous.get("raw", {})
    if cache is not None and cache.exists():
        raw = {p.relative_to(cache).as_posix(): sha256_file(p) for p in sorted(cache.rglob("*.gz"))}
    manifest = {"note": "sha256 of every committed rain-gap file, and of the raw downloads in the "
                        "git-ignored out/rain-gap-cache/ as they were when the derived table was built. "
                        "Open-Meteo responses include a generation time, so a re-download differs in bytes.",
                "files": files, "raw": raw}
    path.write_text(json_text(manifest), encoding="utf-8")
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--fetch", action="store_true",
                        help="download missing raw files into out/rain-gap-cache/ and rebuild the derived table")
    args = parser.parse_args(argv)
    protocol, sha = load_protocol()
    if args.fetch:
        check = fetch_all(protocol)
        write_json(build_derived(protocol, sha, CACHE, check), DERIVED_PATH)
    derived = read_derived()
    if derived.get("protocol_sha256") != sha:
        raise SystemExit("The derived table was built under a different protocol; run with --fetch.")
    summary, events = analyse(derived, protocol, sha)
    (EVIDENCE / "summary.json").write_text(json_text(summary), encoding="utf-8")
    (EVIDENCE / "event_hours.csv").write_text(events_csv(events), encoding="utf-8")
    (EVIDENCE / "report.md").write_text(render_report(summary, protocol), encoding="utf-8")
    write_figures(summary, events, EVIDENCE / "figures", protocol)
    write_manifest(EVIDENCE, CACHE if args.fetch else None)
    head = summary["headline"]
    print(f"Headline: {head['k']} of {head['n']} gauge-hours >= {head['threshold_mm']:g} mm had grid "
          f"< {head['grid_low_mm']:g} mm ({pct(head)}; interval {interval_text(head)}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
