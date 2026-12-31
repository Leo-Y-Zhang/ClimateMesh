"""Leaf node adapter: one physical Pico 2 W leaf node over the rest of the mesh.

The leaf (firmware/leaf_node/) measures standing-water depth and rainfall at
one spot and serves its latest reading as JSON at http://<leaf>/reading. This
adapter polls it from the hub (the Pi opens no port of its own), checks each
answer strictly, and turns it into the canonical reading for the node the leaf
stands in for. Nothing downstream changes: the risk engine, AI, dashboard and
database see the same reading shape as from every other source.

That node's water level is the larger of
  (a) the leaf's rain today, through the same ``_water_level_proxy`` the
      recorded-event replay uses for Environment Agency gauge rain, and
  (b) the measured depth on the site's own scale (data/sensor_config.json):
      ``dry_depth_cm`` or less reads as the site's dry baseline, and
      ``flood_depth_cm`` reads FLOOD_LEVEL_M, where the engine's water score
      reaches the CRITICAL band.
The leaf measures nothing else, so the node's other channels come from the
path the node would use without it (the live API, or the simulation), never
from a demo scenario's deltas, and the reading is flagged
``quality_flag="estimated"``, as the Vernier node's is.

Source honesty (the judged invariant):
  * ``source="hardware"`` only from a real answer: a valid reading the leaf
    served, measured at most ``fresh_seconds`` ago, with a new sequence number;
  * when answers stop or fail the checks, the last good reading is re-used for
    up to ``stale_seconds`` and flagged "stale" (as run.py does after a failed
    live read), then the node falls back to its normal source flagged
    "missing" (as the Vernier node does), unless the table below keeps it;
  * a leaf that has never answered never produces ``source="hardware"``.

Never calm without data. "No depth" is no answer at all, one of the statuses
``too_close``, ``no_echo``, ``too_far`` and ``no_signal``, or a distance well
beyond the dry ground (a knocked sensor). None of them means "dry":

  =======================  ==============  ========================  =================
  last depth and trend     now             what the node shows       "check the sensor"
  =======================  ==============  ========================  =================
  any                      a depth         that depth                no
  dry                      no depth, up    the last depth, "stale"   no: a leaf or an
                           to 60 s         after 15 s                insect in front
  dry                      no depth, over  its normal source,        yes
                           60 s            "missing"
  wet and rising           ``too_close``   the highest level, until  yes, at once
                                           the next depth
  wet and rising           any other no    the last level, "stale"   yes, after 60 s
                           depth           after 15 s, until the
                                           next depth
  wet, steady or falling   any no depth    the last level, as above  yes, after 60 s
  none since the hub       any no depth    its normal source,        yes, after 60 s
  started, and none kept                   "missing"
  wet, before the hub      any no depth    that level, "stale" from  yes, after 60 s,
  started again                            the first second on       with its day and time
  =======================  ==============  ========================  =================

A distance that has not moved by a millimetre for two days is no depth either ("frozen"):
even with no jitter at all, the air of two days outdoors moves the echo of a working
sensor (in a heated room or a culvert it may not, and a healthy one is called frozen). It
ends with the next distance that is different, so a flood after a wrong "frozen" is seen
with the second depth.

A restart of the hub forgets nothing that matters: the status file keeps the last level if
it was wet, today's rain and how long the distance has stood still. An old "dry" is not
read back, and what is read back is never called fresh. The first depth after the restart
counts at once unless it is lower than the kept one.

One reading alone decides nothing. A depth counts once a second one has come, and
then the middle one of the last three is "the last depth", so a flood is seen one
reading (2 s) later. With answers without a depth in between, the second one has to
come within 15 s, or within 60 s if both agree to 3 cm and nothing sat on the sensor
("too_close") in between; until a depth counts, the wait for "check the sensor" goes
on. After an answer without a depth a level falls only on three depths in a row. Only
the first depth after a start of the hub counts at once. What this cannot tell from
water: something in the beam for two readings or more. What it misses: water that
rises over the sensor in under about 5 s, seen once at most.

"Wet" is deeper than ``dry_depth_cm``. "Rising" is ``RISE_CM`` or more above the
lowest depth of the ten minutes up to the last one (after a longer silence: above
the last one before it). How long ago that last depth
was changes nothing: silence never lowers a level. Past 60 s a level is kept only
if the engine scores it above 0 (``CALM_LEVEL_M``) and the node's normal source is
not higher still. Rain follows the same rule: when the leaf restarts, or its count
goes back, the rain already counted today stays counted. Whether a level is a
flood or a sensor to check remains the engine's decision, from the neighbours.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import socket
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from config.nodes import NODES_BY_ID
from sensors.api_adapter import ApiUnavailable, _water_level_proxy
from sensors.base import MEASUREMENT_FIELDS, SensorAdapter, make_reading, utc_now_iso
from sensors.simulated_adapter import SimulatedAdapter

logger = logging.getLogger("climate_mesh.sensors.leaf")

DATA = Path(__file__).parent.parent / "data"
CONFIG_PATH = DATA / "sensor_config.json"
STATUS_PATH = DATA / "leaf_status.json"     # written for the dashboard; git-ignored

MAX_BODY_BYTES = 4096
# backend/risk_engine.py's water sub-score reaches 80, the CRITICAL band, at
# 4.5 m and 100 at 8 m. tests/test_leaf_adapter.py checks both stay true.
FLOOD_LEVEL_M = 4.5
MAX_LEVEL_M = 8.0
CALM_LEVEL_M = 1.2           # the water sub-score is 0 up to here
# Rising: this much above the lowest depth of the ten minutes up to the last one.
RISE_CM = 1.0
RISE_WINDOW_S = 600.0
# One lone round of pings decides nothing: an insect crosses the beam, a stray echo under
# water says "dry". The middle one of the last three depths counts, so a flood is seen one
# reading (2 s) later. After a gap, a level falls only on this many depths in a row.
IN_A_ROW = 3
AGREE_S = 15.0               # with answers without a depth in between, how far apart two may be
ALIKE_S, ALIKE_CM = 60.0, 3.0   # or this far, if they agree: a sensor that hears only now and then
# No water level explains a surface further away than the dry ground by more than
# both of these. Very cold air alone reads about 5% long; the pings are good to 0.3 cm.
BEYOND_DRY_CM = 3.0
BEYOND_DRY_SHARE = 0.10
# A distance that never moves by a millimetre (the leaf rounds to one) is no measurement.
# In 25 sensor weeks of recorded London weather one without any jitter stood still for 40 h at most.
FROZEN_S = 48 * 3600.0
# Scenario labels of readings whose values no demo scenario has changed.
_UNMODIFIED = ("observed", "none", "normal")


class LeafError(Exception):
    """A poll that gave no usable reading. The message says why, in plain words."""


# --- Configuration ------------------------------------------------------------------

@dataclass(frozen=True)
class LeafConfig:
    address: str                 # "192.168.1.50" or "climate-leaf.local", optionally ":port"
    node_id: str                 # the mesh node the leaf stands in for
    dry_depth_cm: float = 0.5    # this depth or less counts as dry (ripples, sensor noise)
    flood_depth_cm: float = 10.0 # the depth at which this site floods
    timeout_s: float = 2.0
    fresh_s: float = 15.0
    stale_s: float = 60.0

    @property
    def host(self) -> str:
        return self.address.rsplit(":", 1)[0]

    @property
    def port(self) -> int:
        return int(self.address.rsplit(":", 1)[1]) if ":" in self.address else 80


_ADDRESS = re.compile(r"[A-Za-z0-9.-]{1,253}(:[0-9]{1,5})?")


def address_problem(address) -> str | None:
    """What is wrong with a leaf address, or None if it is usable."""
    if not isinstance(address, str) or not _ADDRESS.fullmatch(address):
        return "address must be an IP address or a name, with an optional :port"
    if ":" in address and not 1 <= int(address.rsplit(":", 1)[1]) <= 65535:
        return "address port must be 1 to 65535"
    return None


def _setting(section: dict, key: str, default: float, low: float, high: float) -> float:
    value = section.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise ValueError(f"{key} must be a number from {low:g} to {high:g}")
    return float(value)


def load_config(path=None) -> tuple[LeafConfig | None, str]:
    """The leaf's settings from sensor_config.json, or (None, the reason there are none).

    Never raises: a missing or broken section means "no leaf", in the same way
    the Vernier node's configured id falls back rather than stopping a run.
    """
    path = Path(path) if path is not None else CONFIG_PATH
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, f"{path.name} not found"
    except (OSError, ValueError, RecursionError):
        return None, f"{path.name} is not valid JSON"
    section = raw.get("leaf_node") if isinstance(raw, dict) else None
    if not isinstance(section, dict):
        return None, "no leaf_node section"
    address = section.get("address")
    if address is None or address == "":
        return None, "no leaf address set (leaf_node.address)"
    try:
        if address_problem(address):
            raise ValueError(address_problem(address))
        node_id = section.get("node_id")
        if not isinstance(node_id, str) or node_id not in NODES_BY_ID:
            raise ValueError(f"node_id {node_id!r} is not a node in config/nodes.py")
        dry = _setting(section, "dry_depth_cm", 0.5, 0, 500)
        flood = _setting(section, "flood_depth_cm", 10.0, 0.1, 500)
        if flood <= dry:
            raise ValueError("flood_depth_cm must be more than dry_depth_cm")
        timeout = _setting(section, "timeout_seconds", 2.0, 0.2, 10)
        fresh = _setting(section, "fresh_seconds", 15.0, 2, 600)
        stale = _setting(section, "stale_seconds", 60.0, 2, 3600)
        if stale < fresh:
            raise ValueError("stale_seconds must be at least fresh_seconds")
    except ValueError as error:
        return None, f"leaf_node: {error}"
    return LeafConfig(address, node_id, dry, flood, timeout, fresh, stale), "ok"


# --- Talking to the leaf ---------------------------------------------------------

def fetch(host: str, port: int, timeout_s: float, limit: int = MAX_BODY_BYTES) -> bytes:
    """GET /reading from the leaf and return the body, or raise LeafError.

    The whole exchange has one deadline, so a leaf that answers a byte at a
    time cannot hold the engine up, and anything bigger than ``limit`` is
    refused before it is parsed.
    """
    deadline = time.monotonic() + timeout_s
    request = (f"GET /reading HTTP/1.0\r\nHost: {host}\r\nAccept: application/json\r\n"
               "Connection: close\r\n\r\n").encode("ascii")
    data = b""
    try:
        with socket.create_connection((host, port), timeout=timeout_s) as sock:
            sock.sendall(request)
            while True:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise LeafError(f"no complete answer within {timeout_s:g} s")
                sock.settimeout(left)
                chunk = sock.recv(4096)
                if not chunk:
                    break
                data += chunk
                if len(data) > limit + 1024:          # 1 KiB allowed for the headers
                    raise LeafError(f"answer larger than {limit} bytes")
    except TimeoutError:
        raise LeafError(f"no complete answer within {timeout_s:g} s") from None
    except OSError as error:
        raise LeafError(f"could not reach the leaf at {host}:{port} "
                        f"({error.strerror or error})") from None
    return _http_body(data, limit)


def _http_body(data: bytes, limit: int) -> bytes:
    head, separator, body = data.partition(b"\r\n\r\n")
    status = head.split(b"\r\n", 1)[0].split()
    if (not separator or len(status) < 2 or not status[0].startswith(b"HTTP/")
            or not re.fullmatch(rb"[0-9]{3}", status[1])):
        raise LeafError("not an HTTP answer")
    if status[1] != b"200":
        raise LeafError(f"HTTP {status[1].decode('ascii')}")
    headers = {}
    for line in head.split(b"\r\n")[1:]:
        name, _, value = line.partition(b":")
        headers[name.strip().lower()] = value.strip()
    if headers.get(b"content-type", b"").split(b";")[0].strip() != b"application/json":
        raise LeafError("answer is not JSON (wrong Content-Type)")
    if b"transfer-encoding" in headers:
        raise LeafError("chunked answers are not accepted")
    if len(body) > limit:
        raise LeafError(f"answer larger than {limit} bytes")
    length = headers.get(b"content-length")
    if length is not None and length != str(len(body)).encode():
        raise LeafError("answer cut short (Content-Length does not match)")
    return body


# --- Checking an answer ------------------------------------------------------------

_FIELDS = {"schema", "board", "boot_id", "seq", "uptime_s", "age_s", "distance_cm", "depth_cm",
           "dry_distance_cm", "tips_total", "mm_per_tip", "rain_60min_mm", "rain_today_mm",
           "rain_day", "health"}
_HEALTH = {"distance", "pings_valid", "pings", "rain_switch", "bounces_ignored", "clock",
           "wifi_rssi"}
_DISTANCE_STATUSES = ("ok", "no_signal", "no_echo", "too_close", "too_far")


def _no_duplicates(pairs):
    fields = {}
    for key, value in pairs:
        if key in fields:
            raise LeafError(f"field {key!r} appears twice")
        fields[key] = value
    return fields


def _not_a_number(name):
    raise ValueError(f"{name} is not a number")


def _exact_fields(obj: dict, expected: set, prefix: str) -> None:
    missing, extra = sorted(expected - obj.keys()), sorted(obj.keys() - expected)
    if missing:
        raise LeafError(f"missing field {prefix}{missing[0]}")
    if extra:
        raise LeafError(f"unexpected field {prefix + extra[0]!r}")


def _whole(obj, key, low, high, prefix=""):
    value = obj[key]
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise LeafError(f"{prefix}{key} must be a whole number from {low} to {high}")
    return value


def _number(obj, key, low, high, prefix="", nullable=False):
    value = obj[key]
    if value is None and nullable:
        return None
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or (isinstance(value, float) and not math.isfinite(value))
            or not low <= value <= high):
        raise LeafError(f"{prefix}{key} must be a number from {low:g} to {high:g}")
    return value


def _choice(obj, key, choices, prefix=""):
    if obj[key] not in choices:
        raise LeafError(f"{prefix}{key} must be one of {', '.join(choices)}")


def _day(value) -> None:
    if isinstance(value, str):
        if re.fullmatch(r"boot\+[0-9]{1,5}", value):
            return
        if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            try:
                date.fromisoformat(value)
                return
            except ValueError:
                pass
    raise LeafError("rain_day must be a date such as 2026-12-15, or boot+N")


def parse_payload(body: bytes) -> dict:
    """Check a leaf's answer strictly and return it, or raise LeafError saying what is wrong.

    Every field must be present, of the right type and inside a physical
    range; nothing else may be there; and the depth must agree with the
    distance it was worked out from.
    """
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        raise LeafError("answer is not UTF-8 text") from None
    try:
        payload = json.loads(text, object_pairs_hook=_no_duplicates,
                             parse_constant=_not_a_number)
    except ValueError:
        raise LeafError("answer is not valid JSON") from None
    except RecursionError:
        raise LeafError("answer is nested too deeply to be a reading") from None
    if not isinstance(payload, dict):
        raise LeafError("answer is not a JSON object")
    _exact_fields(payload, _FIELDS, "")
    health = payload["health"]
    if not isinstance(health, dict):
        raise LeafError("health is not an object")
    _exact_fields(health, _HEALTH, "health.")

    _whole(payload, "schema", 1, 1)
    board = payload["board"]
    if not (isinstance(board, str) and 0 < len(board) <= 64 and board.isascii()
            and board.isprintable()):
        raise LeafError("board must be a short printable name")
    if not (isinstance(payload["boot_id"], str)
            and re.fullmatch(r"[0-9a-f]{8}", payload["boot_id"])):
        raise LeafError("boot_id must be 8 hex digits")
    _whole(payload, "seq", 1, 2**31 - 1)
    _whole(payload, "uptime_s", 0, 10 * 365 * 86400)
    _number(payload, "age_s", 0, 3600)
    _number(payload, "distance_cm", 0, 1000, nullable=True)
    _number(payload, "depth_cm", 0, 1000, nullable=True)
    _number(payload, "dry_distance_cm", 1, 1000)
    _whole(payload, "tips_total", 0, 10**7)
    _number(payload, "mm_per_tip", 0.01, 10)
    _number(payload, "rain_60min_mm", 0, 1000)
    _number(payload, "rain_today_mm", 0, 5000)
    _day(payload["rain_day"])

    _choice(health, "distance", _DISTANCE_STATUSES, "health.")
    pings = _whole(health, "pings", 1, 50, "health.")
    _whole(health, "pings_valid", 0, pings, "health.")
    _choice(health, "rain_switch", ("ok", "stuck_closed"), "health.")
    _whole(health, "bounces_ignored", 0, 10**7, "health.")
    _choice(health, "clock", ("ntp", "unset"), "health.")
    if health["wifi_rssi"] is not None:
        _whole(health, "wifi_rssi", -127, 0, "health.")

    measured = health["distance"] == "ok"
    for key in ("distance_cm", "depth_cm"):
        if (payload[key] is None) == measured:
            raise LeafError(f"{key} must be {'a number' if measured else 'null'} "
                            f"when health.distance is {health['distance']}")
    if measured:
        expected = max(0.0, payload["dry_distance_cm"] - payload["distance_cm"])
        if abs(payload["depth_cm"] - expected) > 0.2:
            raise LeafError("depth_cm does not match dry_distance_cm - distance_cm")
    return payload


# --- Water level -----------------------------------------------------------------

def london_today() -> str:
    return datetime.now(ZoneInfo("Europe/London")).date().isoformat()


def depth_level(environment: str, depth_cm: float, config: LeafConfig) -> float:
    """Measured depth on the site's scale, in the engine's water-level metres.

    ``dry_depth_cm`` or less gives the site's dry baseline (the same baseline
    the rain proxy starts from); ``flood_depth_cm`` gives FLOOD_LEVEL_M; in
    between is a straight line, carried on above the flood depth up to
    MAX_LEVEL_M.
    """
    dry = _water_level_proxy(environment, 0.0)
    fraction = ((depth_cm - config.dry_depth_cm)
                / (config.flood_depth_cm - config.dry_depth_cm))
    return min(MAX_LEVEL_M, dry + max(0.0, fraction) * (FLOOD_LEVEL_M - dry))


def depth_problem(payload: dict) -> str | None:
    """Why this answer gives no water depth, or None if it gives one.

    One of the leaf's own statuses, or "moved": the surface is further away than
    the dry ground, so the depth of 0 worked out from it means nothing.
    """
    if payload["depth_cm"] is None:
        return payload["health"]["distance"]
    dry = payload["dry_distance_cm"]
    beyond = payload["distance_cm"] - dry
    return "moved" if beyond > max(BEYOND_DRY_CM, BEYOND_DRY_SHARE * dry) else None


def _day_and_time(utc) -> str:
    """A stored UTC time as "14 Dec 2026, 09:31" in London; an unknown or impossible one in words."""
    try:
        then = datetime.fromisoformat(utc)
        if then <= datetime.now(timezone.utc):
            local = then.astimezone(ZoneInfo("Europe/London"))
            return f"{local.day} {local:%b %Y, %H:%M}"
    except (TypeError, ValueError, OverflowError):
        pass
    return "before the hub started again; we do not know when"


def _right_day(payload: dict, today: str) -> bool:
    return payload["rain_day"] == today or payload["rain_day"].startswith("boot+")


def leaf_water_level(environment: str, payload: dict, config: LeafConfig,
                     today: str) -> tuple[float, str]:
    """(water level in metres, "depth" or "rain") of one answer: the larger of the two.

    Today's rain counts only when the leaf's day is today in London. A leaf
    whose clock is not set yet ("boot+N") counts since it started, which is
    the best figure it has.
    """
    rain_mm = payload["rain_today_mm"] if _right_day(payload, today) else 0.0
    from_rain = _water_level_proxy(environment, rain_mm)
    if depth_problem(payload):
        return from_rain, "rain"
    from_depth = depth_level(environment, payload["depth_cm"], config)
    return (from_depth, "depth") if from_depth >= from_rain else (from_rain, "rain")


# --- The adapter ---------------------------------------------------------------

# Why there is no depth, in the words of the "check the sensor" alert.
_NO_DEPTH = {
    "too_close": "something is right in front of it",
    "no_echo": "it hears no echo",
    "too_far": "it sees nothing in range",
    "no_signal": "its distance sensor does not answer",
    "moved": "it sees further than the dry ground, so it may have been knocked",
    "frozen": "its distance has not moved by a millimetre for two days, so it may be stuck",
}


class LeafNodeAdapter(SensorAdapter):
    """The leaf's node from the leaf; every other node from ``base``.

    ``base`` is the adapter the mesh would use without the leaf: the live API
    (asked at most once a minute), the simulation, or the bench demo. The
    leaf itself is polled on every read, every two seconds.
    """

    poll_interval_s = 2.0        # run.py polls this often, whatever the base is
    API_REFRESH_S = 60.0         # the live API is asked at most this often

    def __init__(self, config: LeafConfig, base: SensorAdapter, *, seed: int = 1234,
                 fetch_body=None, clock=time.monotonic, status_path: Path | None = None,
                 today=london_today):
        self.config = config
        self.node_id = config.node_id
        self._environment = NODES_BY_ID[config.node_id]["environment"]
        self._base = base
        self._calm = SimulatedAdapter(demo=True, seed=seed)   # the site with no scenario
        self._sim = SimulatedAdapter(demo=False, seed=seed)   # if the live API never answers
        self._fetch_body = fetch_body or (
            lambda: fetch(config.host, config.port, config.timeout_s))
        self._clock = clock
        self._today = today
        self.status_path = Path(status_path) if status_path else STATUS_PATH
        self._last: dict | None = None   # last accepted reading and when it was measured
        self._old_boots: list[str] = []
        # What the leaf last knew about the water (the table at the top of this file).
        self._depths: list[tuple[float, float]] = []   # (when, cm): ten minutes up to the last
        self._heard: list[tuple[float, float]] = []    # the last three as they came in
        self._in_a_row = 0                             # answers with a depth since one without
        self._why = "no_signal"                         # the last reason for no depth
        self._no_depth: str | None = None              # why its last answer gave no depth
        self._still = {"cm": None, "at": clock(), "seconds": 0.0}   # how long it has not moved
        self._depth_utc: str | None = None             # when the last depth was measured
        self._read_back = False                        # is it from before the hub started again?
        self._covered = -math.inf                      # when it last answered "too_close"
        self._reached = False                          # rising water came too close to measure
        self._rain = {"day": None, "before": 0.0, "last": 0.0}   # mm counted today
        self._rain_level = 0.0
        self._water = (0.0, "rain")                    # (level, where from) as of the last poll
        self._since: dict[str, float] = {}             # when each problem in the answers began
        self._started = clock()
        self._api_cache: list[dict] | None = None
        self._api_due = float("-inf")
        self.last_error: str | None = None
        self.state = "waiting"           # waiting, live, stale, held or fallback
        self.source = getattr(base, "source", "simulation")
        self._read_status()

    def probe(self) -> bool:
        """Poll once now. True, and source "hardware", if the leaf has just measured the water."""
        self.state = self._poll()
        if self.state == "live":
            self.source = "hardware"
        return self.state == "live"

    def read_all(self, scenario: str = "none", tick: float = 0.0) -> list[dict]:
        readings = self._mesh(scenario, tick)
        index = next(i for i, r in enumerate(readings) if r["node_id"] == self.node_id)
        self.state = self._poll()
        if self.state == "held" and self._water[0] <= readings[index]["water_level"]:
            self.state = "fallback"      # the normal source is at least as high
        if self.state in ("live", "stale", "held"):
            quality = "estimated" if self.state == "live" else "stale"
            readings[index] = self._leaf_reading(readings[index], tick, quality)
        else:
            # The normal fallback chain, flagged so it is never taken for the leaf.
            readings[index] = dict(readings[index], quality_flag="missing")
        self._write_status()
        return readings

    def cleanup(self) -> None:
        self._base.cleanup()

    # -- polling --

    def _poll(self) -> str:
        now = self._clock()
        try:
            self._accept(parse_payload(self._fetch_body()), now)
            error = None
        except LeafError as problem:
            error = str(problem)
        if error != self.last_error and error is not None:
            logger.warning("Leaf node %s: %s", self.config.address, error)
        self.last_error = error
        level, measured_at = 0.0, -math.inf            # no depth since the hub started
        if self._reached:
            level = MAX_LEVEL_M
            measured_at = self._last["measured_at"] if self._last else -math.inf
        elif self._depths:
            measured_at, depth_cm = self._depths[-1]
            level = depth_level(self._environment, depth_cm, self.config)
        self._water = ((level, "depth") if level >= self._rain_level
                       else (self._rain_level, "rain"))
        age = now - measured_at
        if age <= self.config.fresh_s:
            return "live"
        if age <= self.config.stale_s:
            return "stale"
        if self._water[0] > CALM_LEVEL_M:
            return "held"
        return "waiting" if self._last is None else "fallback"

    def _accept(self, payload: dict, now: float) -> None:
        """Keep a reading if it is new; refuse one that goes backwards."""
        boot, seq = payload["boot_id"], payload["seq"]
        last = self._last["payload"] if self._last else None
        if last is not None and boot == last["boot_id"]:
            if seq < last["seq"]:
                raise LeafError(f"sequence number went back from {last['seq']} to {seq}: "
                                "an old answer replayed")
            if seq == last["seq"]:
                return                    # the same measurement again: nothing new
        elif boot in self._old_boots:
            raise LeafError("answer from an earlier start-up of the leaf (replayed or delayed)")
        elif last is not None:
            self._old_boots = (self._old_boots + [last["boot_id"]])[-8:]
        measured_utc = datetime.now(timezone.utc) - timedelta(seconds=payload["age_s"])
        self._last = {"payload": payload, "measured_at": now - payload["age_s"],
                      "measured_utc": measured_utc.isoformat()}
        frozen, today = self._is_frozen(payload), self._today()
        self._no_depth = no_depth = depth_problem(payload) or ("frozen" if frozen else None)
        counted = self._remember_depth(payload, no_depth)
        if counted:
            self._depth_utc, self._read_back = self._last["measured_utc"], False
        for name, wrong in (("depth", no_depth is not None or (not counted and "depth" in self._since)),
                            ("rain", payload["health"]["rain_switch"] != "ok"),
                            ("clock", not _right_day(payload, today))):
            if wrong:
                self._since.setdefault(name, now)
            else:
                self._since.pop(name, None)
        self._rain_level = _water_level_proxy(self._environment,
                                              self._rain_so_far(payload, today, now))

    def _is_frozen(self, payload: dict) -> bool:
        """True once the distance has been exactly the same for too long, until it moves."""
        still, cm, when = self._still, payload["distance_cm"], self._last["measured_at"]
        if cm is not None:
            if cm != still["cm"]:
                still.update(cm=cm, seconds=0.0)
            else:                                      # a silence is no proof of anything
                still["seconds"] += min(when - still["at"], self.config.stale_s)
            still["at"] = when
        return still["seconds"] >= FROZEN_S

    def _lasting(self, problem: str, now: float) -> bool:
        """True once a problem has been in every answer for more than ``stale_s``."""
        return now - self._since.get(problem, now) > self.config.stale_s

    def _remember_depth(self, payload: dict, no_depth: str | None) -> bool:
        """Take in a depth; False when there is none, or a lone one that does not count yet."""
        if no_depth is None:
            when, cm = self._last["measured_at"], payload["depth_cm"]
            self._in_a_row += 1
            others = [d for d in self._heard
                      if self._in_a_row > 1 or when - d[0] <= AGREE_S
                      or (when - d[0] <= ALIKE_S and abs(cm - d[1]) <= ALIKE_CM
                          and d[0] > self._covered)][-2:]
            self._heard = others + [(when, cm)]
            if self._depths:
                if not others and not (self._read_back and cm >= self._depths[-1][1]):
                    return False                 # a lone one: wait for the next, 2 s later
                before = self._depths[-1][1]
                cm = sorted([before, *(d for _, d in self._heard)][-3:])[1]
                if self._in_a_row < IN_A_ROW:
                    cm = max(cm, before)
            self._depths = [d for d in self._depths if when - d[0] <= RISE_WINDOW_S]
            self._depths.append((when, cm))
            if self._in_a_row >= IN_A_ROW:
                self._reached = False
            return True
        self._in_a_row, self._why = 0, no_depth
        if no_depth == "too_close":
            self._covered = self._last["measured_at"]
        if no_depth == "too_close" and self._depths:
            last = self._depths[-1][1]
            rise = last - min(cm for _, cm in self._depths)
            if last > self.config.dry_depth_cm and rise >= RISE_CM:
                self._reached = True
        return False

    def _rain_so_far(self, payload: dict, today: str, now: float) -> float:
        """Rain today in mm. A count that goes back never takes away rain already counted.

        Around midnight the leaf's day and the hub's differ for a moment, and the
        count waits. If they still differ after ``stale_s``, the leaf's day is used.
        """
        rain = self._rain
        if rain["day"] != today:
            rain.update(day=today, before=0.0, last=0.0)
        if _right_day(payload, today) or self._lasting("clock", now):
            if payload["rain_today_mm"] < rain["last"]:
                rain["before"] += rain["last"]
            rain["last"] = payload["rain_today_mm"]
        return rain["before"] + rain["last"]

    # -- what needs a person --

    def sensor_problems(self) -> list[tuple[str, str]]:
        """(node id, message) for every sensor somebody has to look at, in plain words."""
        now, found = self._clock(), []
        heard = self._last["measured_at"] if self._last else self._started
        silent = now - heard > self.config.stale_s
        if silent or self._reached or self._lasting("depth", now):
            what = ("it has stopped answering" if silent and self._last else
                    "it has not answered yet" if silent else
                    "the water was rising, and now something is right in front of it. "
                    "It may be the water" if self._reached else
                    _NO_DEPTH[self._why])
            found.append(what + (
                ". We do not know if there is water there now"
                if self.state in ("waiting", "fallback") else
                ". This place stays at a high level until the sensor can measure again"
                + (f". What it last measured is from {_day_and_time(self._depth_utc)}"
                   if self._read_back else "")))
        if not silent and self._lasting("rain", now):
            found.append("its rain gauge is stuck, so it cannot count the rain")
        if not silent and self._lasting("clock", now):
            found.append("its clock shows another day, so its rain count may be wrong")
        name = NODES_BY_ID[self.node_id]["node_name"]
        return ([(self.node_id, f"Check the sensor at {name}: {what}.") for what in found]
                + getattr(self._base, "sensor_problems", list)())

    # -- building readings --

    def _mesh(self, scenario: str, tick: float) -> list[dict]:
        """Readings for the whole mesh from the base, asking a live API once a minute."""
        if getattr(self._base, "source", None) != "api":
            return self._base.read_all(scenario, tick)
        now = self._clock()
        if now >= self._api_due:
            self._api_due = now + self.API_REFRESH_S
            try:
                self._api_cache = self._base.read_all(scenario, tick)
            except ApiUnavailable as error:
                logger.warning("Live API failed (%s); re-using its last readings as stale", error)
                if self._api_cache is not None:
                    self._api_cache = [dict(r, quality_flag="stale", timestamp=utc_now_iso())
                                       for r in self._api_cache]
        if self._api_cache is None:       # never answered: a labelled simulation fills the map
            return self._sim.read_all(scenario, tick)
        return [dict(r) for r in self._api_cache]

    def _leaf_reading(self, base_reading: dict, tick: float, quality: str) -> dict:
        estimates = base_reading
        if base_reading["scenario"] not in _UNMODIFIED:
            # A demo scenario is acting on the simulated mesh. The leaf's site
            # is real, so its unmeasured channels take the calm baseline.
            estimates = next(r for r in self._calm.read_all("normal", tick)
                             if r["node_id"] == self.node_id)
        channels = {k: estimates[k] for k in MEASUREMENT_FIELDS if k != "water_level"}
        return make_reading(NODES_BY_ID[self.node_id], water_level=self._water[0],
                            source="hardware", quality_flag=quality, scenario="observed",
                            **channels)

    # -- status for the dashboard --

    def status(self) -> dict:
        payload = self._last["payload"] if self._last else None
        level = used = None
        if self.state in ("live", "stale", "held"):
            level, used = self._water
        return {
            "written_utc": utc_now_iso(),
            "address": self.config.address,
            "node_id": self.node_id,
            "state": self.state,
            "last_error": self.last_error,
            "last_reading_utc": self._last["measured_utc"] if self._last else self._depth_utc,
            "fresh_seconds": self.config.fresh_s,
            "stale_seconds": self.config.stale_s,
            "dry_depth_cm": self.config.dry_depth_cm,
            "flood_depth_cm": self.config.flood_depth_cm,
            "water_level_m": None if level is None else round(level, 3),
            "water_from": used,
            "no_depth": self._no_depth,
            "reading": payload,
            "kept": {"depth_utc": self._depth_utc,
                     "depth_cm": self._depths[-1][1] if self._depths else None,
                     "lowest_cm": min((cm for _, cm in self._depths), default=None),
                     "reached": self._reached, "rain": self._rain,
                     "still_cm": self._still["cm"], "still_s": self._still["seconds"]},
        }

    def _read_status(self) -> None:
        """After a restart of the hub: take back what the status file says about the water.

        Its times come from a clock that may have been wrong, so whatever was read back is
        old. A file that is damaged, or about another place, gives nothing.
        """
        try:
            status = json.loads(self.status_path.read_text(encoding="utf-8"))
            if status["node_id"] != self.node_id:
                return
            kept, rain = status["kept"], status["kept"]["rain"]
            depth, lowest, still = (_number(kept, key, 0, 1000, nullable=True)
                                    for key in ("depth_cm", "lowest_cm", "still_cm"))
            still_s = _number(kept, "still_s", 0, 10**9)
            before, last = (_number(rain, key, 0, 10**6) for key in ("before", "last"))
            reached, depth_utc, day = kept["reached"], kept["depth_utc"], rain["day"]
        except (OSError, ValueError, KeyError, TypeError, RecursionError, LeafError):
            return
        self._still.update(cm=still, seconds=still_s)
        if depth is not None and lowest is not None and depth > self.config.dry_depth_cm:
            self._depths = [(-math.inf, lowest), (-math.inf, depth)]
            self._depth_utc, self._reached = depth_utc, reached is True
            self._read_back = True
        if day == self._today():
            self._rain.update(day=day, before=before, last=last)
            self._rain_level = _water_level_proxy(self._environment, before + last)

    def _write_status(self) -> None:
        """Atomically replace the status file. A failure is logged, never raised."""
        temporary = self.status_path.with_name(self.status_path.name + ".tmp")
        try:
            temporary.write_text(json.dumps(self.status()), encoding="utf-8")
            os.replace(temporary, self.status_path)
        except OSError as error:
            logger.warning("Could not write the leaf status file: %s", error)
