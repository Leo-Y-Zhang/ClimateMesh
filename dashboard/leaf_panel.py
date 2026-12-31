"""What the Hardware Readiness tab says about the Pico 2 W leaf node.

The engine writes data/leaf_status.json after every poll of the leaf
(sensors/leaf_adapter.py); the dashboard only reads it, as it only reads the
database. Kept pure (no Streamlit) so the wording is unit-tested in
tests/test_leaf_dashboard.py.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from config.nodes import NODES_BY_ID
from dashboard.formatting import age_phrase
from sensors import leaf_adapter

# A status file older than this means the engine is no longer polling the leaf.
POLL_GAP_S = 60

_DISTANCE_PROBLEMS = {
    "no_signal": "the distance sensor is not answering: check its four wires and power",
    "no_echo": "no echo came back: nothing within range, or a soft or tilted surface",
    "too_close": "something is within 3 cm of the sensor, its blind zone",
    "too_far": "nothing within range of the sensor",
    "moved": "the surface is further away than the dry ground: the sensor may have been "
             "knocked, or the dry distance has to be measured again",
    "frozen": "the distance has not moved by a millimetre for two days: the sensor may be "
              "stuck, so what it says is not believed until it moves",
}
# What its node does while the leaf answers without a depth, by the engine's state.
_WITHOUT_DEPTH = {
    "live": "its node goes by the last depths",
    "stale": "its node re-uses the last level, flagged stale",
    "held": "its node keeps the last high level, flagged stale, until there is a depth again",
    "fallback": "its node is back on its normal source, flagged missing",
}


def read_status(path=None) -> dict | None:
    """The engine's latest leaf status, None if there is none, {} if it is damaged.

    The page looks the node up and prints the texts, so a status without these two
    texts, or with characters that cannot be sent to a browser, is a damaged one."""
    path = Path(path) if path is not None else leaf_adapter.STATUS_PATH
    try:
        status = json.loads(path.read_text(encoding="utf-8"))
        json.dumps(status, ensure_ascii=False).encode("utf-8")
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError):
        return {}
    whole = isinstance(status, dict) and all(isinstance(status.get(key), str) for key in ("node_id", "address"))
    return status if whole else {}


def _age(timestamp, now: datetime) -> float | None:
    """Seconds from a stored UTC timestamp to ``now``, or None if unreadable."""
    try:
        stamped = datetime.fromisoformat(timestamp)
    except (TypeError, ValueError):
        return None
    if stamped.tzinfo is None:
        stamped = stamped.replace(tzinfo=timezone.utc)
    return (now - stamped).total_seconds()


def _since(seconds: float | None) -> str:
    return "unknown" if seconds is None else age_phrase(seconds)


def _health(reading: dict) -> str:
    health = reading["health"]
    parts = [f"distance ok ({health['pings_valid']} of {health['pings']} pings)"
             if health["distance"] == "ok"
             else "distance: " + _DISTANCE_PROBLEMS.get(health["distance"], health["distance"])]
    parts.append("rain switch ok" if health["rain_switch"] == "ok" else
                 "rain switch held closed: the two rain wires may be touching")
    parts.append("clock set" if health["clock"] == "ntp" else
                 "clock not set (today's rain counts since the leaf started)")
    if health.get("wifi_rssi") is not None:
        parts.append(f"Wi-Fi {health['wifi_rssi']} dBm")
    return " · ".join(parts)


def _rows(status: dict, now: datetime) -> list[dict]:
    node_id = status["node_id"]
    node = NODES_BY_ID.get(node_id, {})
    rows = [("Address", status.get("address", "unknown")),
            ("Stands in for", f"{node.get('node_name', node_id)}, node {node_id}")]
    reading = status.get("reading")
    if isinstance(reading, dict):
        flood = status.get("flood_depth_cm")
        no_depth = status.get("no_depth") or (
            reading["health"]["distance"] if reading["depth_cm"] is None else None)
        depth = (f"{reading['depth_cm']:.1f} cm (this site floods at {flood:.1f} cm)"
                 if no_depth is None else
                 "no depth: " + _DISTANCE_PROBLEMS.get(no_depth, "unknown"))
        rain = (f"{reading['tips_total']} tips: {reading['rain_today_mm']:.2f} mm today, "
                f"{reading['rain_60min_mm']:.2f} mm in the last hour")
        if reading["rain_day"].startswith("boot"):
            rain += " (since the leaf started: its clock is not set)"
        rows += [("Last reading", _since(_age(status.get("last_reading_utc"), now))),
                 ("Water depth", depth)]
        if reading["distance_cm"] is not None:
            rows.append(("Distance to surface", f"{reading['distance_cm']:.1f} cm "
                                                f"(dry baseline {reading['dry_distance_cm']:.1f} cm)"))
        rows.append(("Rain gauge", rain))
        if status.get("water_level_m") is not None:
            rows.append(("Water level used",
                         f"{status['water_level_m']:.2f} m, from the {status.get('water_from')}"
                         + ("" if status.get("state") == "live" else ", old")))
        rows += [("Health", _health(reading)),
                 ("Board", f"{reading['board']}, reading #{reading['seq']}, "
                           f"up {age_phrase(reading['uptime_s']).removesuffix(' ago')}")]
    return [{"Item": item, "Value": value} for item, value in rows]


def leaf_panel(status: dict | None, now: datetime | None = None) -> dict:
    """{"tone": "success" | "info" | "warning", "headline": str, "rows": [...]}

    The status file is read from disk, so a damaged one is reported, never
    allowed to stop the tab (and the tabs after it) from rendering.
    """
    try:
        return _panel(status, now or datetime.now(timezone.utc))
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return {"tone": "warning", "rows": [], "headline": (
            "The leaf status file (`data/leaf_status.json`) could not be read. The engine "
            "rewrites it every time it polls the leaf.")}


def _panel(status: dict | None, now: datetime) -> dict:
    if status is None:
        return {"tone": "info", "rows": [], "headline": (
            "No leaf node has been polled. To add one, put its address in "
            "`data/sensor_config.json` and run `python run.py --mode leaf` "
            "(see `docs/leaf_node.md`).")}
    rows = _rows(status, now)
    problem = f" Last problem: {status.get('last_error')}." if status.get("last_error") else ""
    written = _age(status.get("written_utc"), now)
    if written is None or written > POLL_GAP_S:
        return {"tone": "warning", "rows": rows, "headline": (
            f"The engine has not polled the leaf node for {_since(written).removesuffix(' ago')}: "
            "is `run.py` running in leaf, leaf-bench or auto mode? The last known state is below.")}
    reading_age = _since(_age(status.get("last_reading_utc"), now))
    state = status.get("state")
    if status.get("no_depth") and not status.get("last_error") and state in _WITHOUT_DEPTH:
        return {"tone": "warning", "rows": rows, "headline": (
            "Leaf node answers, but gives no water depth: "
            f"{_DISTANCE_PROBLEMS[status['no_depth']]}. Until it does, {_WITHOUT_DEPTH[state]}.")}
    if state == "held":
        return {"tone": "warning", "rows": rows, "headline": (
            "Leaf node not answering: the water was up, so its node keeps the last level "
            f"measured, from {reading_age}, flagged stale, until the leaf answers.{problem}")}
    if state == "live":
        return {"tone": "success", "rows": rows, "headline": (
            f"Leaf node live: last reading {reading_age} from {status.get('address')}.")}
    if state == "stale":
        return {"tone": "warning", "rows": rows, "headline": (
            f"Leaf node not answering: its node re-uses the last reading, from {reading_age}, "
            f"flagged stale.{problem}")}
    if state == "fallback":
        return {"tone": "warning", "rows": rows, "headline": (
            "Leaf node not answering: its node is back on its normal source, flagged missing. "
            f"Last reading {reading_age}.{problem}")}
    return {"tone": "info", "rows": rows, "headline": (
        f"Waiting for the leaf node at {status.get('address')} to answer.{problem}")}
