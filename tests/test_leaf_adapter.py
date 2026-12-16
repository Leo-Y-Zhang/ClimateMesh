"""The hub side of the leaf node: polling, strict validation and provenance.

A stand-in for the Pico listens on 127.0.0.1 and answers the way each test
needs: a good reading, a slow one, an oversized one, malformed JSON, the wrong
types, an old sequence number. Its good answers are built by the firmware's own
``leaf_logic.respond``, and one test serves through the firmware's hardware
layer, so the hub is checked against the code the Pico runs.

The invariant under test: ``source="hardware"`` only after the leaf really
answered with a fresh, valid reading; otherwise the node falls back honestly
("stale" for a short while, then the normal fallback flagged "missing").
"""

from __future__ import annotations

import json
import socket
import threading
import time
from pathlib import Path

import pytest

from backend.risk_engine import _water_sub
from config.nodes import NODES_BY_ID
from sensors import api_adapter, history_adapter
from sensors.api_adapter import ApiUnavailable, _water_level_proxy
from sensors.base import validate_reading
from sensors.leaf_adapter import (
    FLOOD_LEVEL_M, MAX_LEVEL_M, LeafConfig, LeafError, LeafNodeAdapter, depth_level,
    leaf_water_level, load_config, parse_payload,
)
from sensors.simulated_adapter import SimulatedAdapter
from tests.leaf_fakes import echo_for, load_leaf_hw, logic

ROOT = Path(__file__).resolve().parent.parent
NODE = "REGENTS-CANAL"          # a river node with four neighbours


def leaf_payload(depth=0.0, *, seq=1, boot_id="0a1b2c3d", age_s=0.5, day="2026-12-15",
                 tips=0, **changes):
    """A reading exactly as the firmware builds it (dry baseline 50 cm)."""
    node = logic.LeafNode(board="Raspberry Pi Pico W with RP2040", boot_id=boot_id,
                          dry_distance_cm=50.0, mm_per_tip=0.2794)
    node.debouncer.tips = tips
    node.tick(0, day, 1)
    node.measure([echo_for(50.0 - depth)] * 5, 0, clock="ntp", rssi=-60)
    payload = node.payload(int(age_s * 1000))
    payload["seq"] = seq
    payload.update(changes)
    return payload


def make_config(address="127.0.0.1:9", **changes):
    settings = dict(address=address, node_id=NODE, dry_depth_cm=0.5, flood_depth_cm=10.0,
                    timeout_s=0.5, fresh_s=15.0, stale_s=60.0)
    settings.update(changes)
    return LeafConfig(**settings)


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class ScriptedLeaf:
    """A fetch function that returns canned bodies (or raises LeafError) in turn."""

    def __init__(self, *answers):
        self.answers = list(answers)

    def __call__(self):
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, bytes) else json.dumps(answer).encode()


def bench(fetch, tmp_path, clock=None, **config):
    """A leaf adapter over the deterministic demo mesh, with a scripted leaf."""
    return LeafNodeAdapter(make_config(**config), SimulatedAdapter(demo=True), fetch_body=fetch,
                           clock=clock or Clock(), status_path=tmp_path / "leaf_status.json",
                           today=lambda: "2026-12-15")


def node_reading(readings, node_id=NODE):
    return next(r for r in readings if r["node_id"] == node_id)


# --- The stand-in Pico ------------------------------------------------------------

class StandInLeaf:
    """Listens on 127.0.0.1 and answers each request with the next behaviour."""

    def __init__(self):
        self.behaviours: list = []
        self.requests: list[bytes] = []
        self._server = socket.socket()
        self._server.bind(("127.0.0.1", 0))
        self._server.listen(4)
        self._server.settimeout(0.1)
        self.port = self._server.getsockname()[1]
        self.address = f"127.0.0.1:{self.port}"
        self._stop = False
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self):
        while not self._stop:
            try:
                conn, _ = self._server.accept()
            except OSError:
                continue
            with conn:
                conn.settimeout(3)
                request = b""
                try:
                    while b"\r\n\r\n" not in request:
                        chunk = conn.recv(1024)
                        if not chunk:
                            break
                        request += chunk
                    self.requests.append(request)
                    behaviour = (self.behaviours.pop(0) if len(self.behaviours) > 1
                                 else self.behaviours[0])
                    behaviour(conn)
                except OSError:
                    pass

    def close(self):
        self._stop = True
        self._thread.join(2)
        self._server.close()


def answer_json(payload):
    return lambda conn: conn.sendall(logic.respond(b"GET /reading HTTP/1.1\r\n\r\n",
                                                   lambda: payload))


def answer_raw(data):
    return lambda conn: conn.sendall(data)


def answer_nothing(seconds):
    return lambda conn: time.sleep(seconds)


def answer_slowly(data, gap):
    def behaviour(conn):
        for i in range(len(data)):
            conn.sendall(data[i:i + 1])
            time.sleep(gap)
    return behaviour


@pytest.fixture
def pico():
    leaf = StandInLeaf()
    yield leaf
    leaf.close()


def over_http(pico, tmp_path, **config):
    return LeafNodeAdapter(make_config(pico.address, **config), SimulatedAdapter(demo=True),
                           status_path=tmp_path / "leaf_status.json")


# --- Fresh readings ---------------------------------------------------------------

def test_a_fresh_answer_becomes_this_nodes_hardware_reading(pico, tmp_path):
    pico.behaviours.append(answer_json(leaf_payload(depth=6.0)))
    adapter = over_http(pico, tmp_path)
    assert adapter.probe() is True
    assert adapter.source == "hardware"
    readings = adapter.read_all("normal", 0.0)
    assert len(readings) == 20
    for reading in readings:
        validate_reading(reading)
    leaf = node_reading(readings)
    assert (leaf["source"], leaf["quality_flag"], leaf["scenario"]) == ("hardware", "estimated", "observed")
    assert leaf["is_simulated"] is False
    expected = depth_level("river", 6.0, make_config())
    assert leaf["water_level"] == pytest.approx(expected, abs=0.001)
    others = [r for r in readings if r["node_id"] != NODE]
    assert all(r["source"] == "demo" for r in others)
    assert pico.requests[0].startswith(b"GET /reading HTTP/1.")


def test_the_hub_reads_the_firmware_web_server(tmp_path, monkeypatch):
    """End to end in software: the Pico's own serve() code answers the hub's polls."""
    hw, _ = load_leaf_hw(monkeypatch)
    hw.node.tick(0, "2026-12-15", 1)
    hw.node.measure([echo_for(44.0)] * 5, 0, clock="ntp", rssi=-60)
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(2)
    server.settimeout(5)

    def pico():
        for _ in range(2):                            # the probe, then one read
            conn, _ = server.accept()
            hw.serve(conn, 800)

    thread = threading.Thread(target=pico, daemon=True)
    thread.start()
    adapter = LeafNodeAdapter(make_config(f"127.0.0.1:{server.getsockname()[1]}"),
                              SimulatedAdapter(demo=True), status_path=tmp_path / "s.json",
                              today=lambda: "2026-12-15")
    try:
        assert adapter.probe() is True, adapter.last_error
        leaf = node_reading(adapter.read_all("normal", 0.0))
    finally:
        thread.join(5)
        server.close()
    assert (leaf["source"], leaf["quality_flag"]) == ("hardware", "estimated")
    assert leaf["water_level"] == pytest.approx(depth_level("river", 6.0, make_config()), abs=0.01)


def test_the_unmeasured_channels_come_from_the_calm_baseline_not_the_scenario(tmp_path):
    adapter = bench(ScriptedLeaf(leaf_payload(depth=0.0)), tmp_path)
    leaf = node_reading(adapter.read_all("heatwave", 0.0))
    calm = node_reading(SimulatedAdapter(demo=True).read_all("normal", 0.0))
    hot = node_reading(SimulatedAdapter(demo=True).read_all("heatwave", 0.0))
    assert leaf["temperature"] == calm["temperature"] != hot["temperature"]
    assert leaf["air_quality"] == calm["air_quality"]
    assert leaf["source"] == "hardware" and leaf["scenario"] == "observed"


# --- Failed polls never produce hardware --------------------------------------------

BAD_ANSWERS = [
    pytest.param(answer_raw(b"HTTP/1.0 500 Internal Server Error\r\nContent-Type: application/json"
                            b"\r\n\r\n{}"), "HTTP 500", id="server-error"),
    pytest.param(answer_raw(b"HTTP/1.0 200 OK\r\nContent-Type: text/html\r\n\r\n<html></html>"),
                 "not JSON", id="wrong-content-type"),
    pytest.param(answer_raw(b"HTTP/1.0 200 OK\r\nContent-Type: application/json\r\n\r\n{\"seq\": "),
                 "not valid JSON", id="malformed-json"),
    pytest.param(answer_json({"pad": "x" * 5000}), "larger than", id="oversized"),
    pytest.param(answer_raw(b"HTTP/1.0 200 OK\r\nContent-Type: application/json\r\n"
                            b"Transfer-Encoding: chunked\r\n\r\n5\r\n{}..."), "chunked",
                 id="chunked"),
    pytest.param(answer_raw(b"HTTP/1.0 200 OK\r\nContent-Type: application/json\r\n"
                            b"Content-Length: 900\r\n\r\n{}"), "cut short", id="truncated"),
    pytest.param(answer_raw(b"garbage"), "not an HTTP answer", id="not-http"),
    pytest.param(answer_nothing(2.0), "no complete answer", id="timeout"),
    pytest.param(answer_slowly(b"HTTP/1.0 200 OK\r\n" * 4, 0.1), "no complete answer",
                 id="trickle"),
    pytest.param(answer_json(leaf_payload(seq="7")), "seq", id="wrong-type"),
]


@pytest.mark.parametrize("behaviour, why", BAD_ANSWERS)
def test_a_bad_answer_never_becomes_hardware(pico, tmp_path, behaviour, why):
    pico.behaviours.append(behaviour)
    adapter = over_http(pico, tmp_path)
    started = time.monotonic()
    assert adapter.probe() is False
    assert time.monotonic() - started < 1.5          # 0.5 s timeout, never a hang
    assert why in adapter.last_error
    assert adapter.source == "demo"
    readings = adapter.read_all("normal", 0.0)
    assert all(r["source"] != "hardware" for r in readings)
    assert node_reading(readings)["quality_flag"] == "missing"


def test_nothing_listening_is_a_fallback(tmp_path):
    spare = socket.socket()
    spare.bind(("127.0.0.1", 0))
    port = spare.getsockname()[1]
    spare.close()                                     # nothing listens on this port now
    adapter = LeafNodeAdapter(make_config(f"127.0.0.1:{port}"), SimulatedAdapter(demo=True),
                              status_path=tmp_path / "s.json")
    assert adapter.probe() is False
    assert "could not reach" in adapter.last_error
    assert all(r["source"] != "hardware" for r in adapter.read_all("normal", 0.0))


# --- Strict validation ----------------------------------------------------------------

def _mutated(change):
    payload = leaf_payload(depth=4.0)
    change(payload)
    return json.dumps(payload).encode()


def _drop(key):
    return lambda p: p.pop(key)


def _set(key, value):
    return lambda p: p.__setitem__(key, value)


def _health(key, value):
    return lambda p: p["health"].__setitem__(key, value)


INVALID = [
    pytest.param(_mutated(_drop("seq")), "missing", id="missing-field"),
    pytest.param(_mutated(_set("extra", 1)), "unexpected", id="unknown-field"),
    pytest.param(_mutated(_set("seq", True)), "seq", id="bool-is-not-a-number"),
    pytest.param(_mutated(_set("depth_cm", "4.0")), "depth_cm", id="string-number"),
    pytest.param(_mutated(_set("distance_cm", [46.0])), "distance_cm", id="list"),
    pytest.param(_mutated(_set("seq", 0)), "seq", id="seq-zero"),
    pytest.param(_mutated(_set("age_s", -1)), "age_s", id="negative-age"),
    pytest.param(_mutated(_set("mm_per_tip", 0)), "mm_per_tip", id="zero-mm-per-tip"),
    pytest.param(_mutated(_set("rain_today_mm", -0.2)), "rain_today_mm", id="negative-rain"),
    pytest.param(_mutated(_set("boot_id", "ZZZZZZZZ")), "boot_id", id="boot-id-not-hex"),
    pytest.param(_mutated(_set("rain_day", "yesterday")), "rain_day", id="bad-day"),
    pytest.param(_mutated(_set("rain_day", "2026-02-30")), "rain_day", id="impossible-date"),
    pytest.param(_mutated(_set("schema", 2)), "schema", id="future-schema"),
    pytest.param(_mutated(_set("board", "x" * 200)), "board", id="long-board-name"),
    pytest.param(_mutated(_set("health", "ok")), "health", id="health-not-object"),
    pytest.param(_mutated(_health("distance", "fine")), "health.distance", id="bad-status"),
    pytest.param(_mutated(_health("pings_valid", 9)), "pings_valid", id="more-valid-than-pings"),
    pytest.param(_mutated(lambda p: p["health"].pop("clock")), "missing", id="health-missing"),
    pytest.param(_mutated(_health("wifi_rssi", 20)), "wifi_rssi", id="rssi-positive"),
    pytest.param(_mutated(_set("depth_cm", None)), "depth_cm", id="ok-without-depth"),
    pytest.param(_mutated(_set("depth_cm", 30.0)), "does not match", id="depth-disagrees"),
    pytest.param(b'{"seq": 1, "seq": 2}', "twice", id="duplicate-key"),
    pytest.param(json.dumps(leaf_payload()).replace('"age_s": 0.5', '"age_s": 1e400').encode(),
                 "age_s", id="overflows-to-infinity"),
    pytest.param(json.dumps(leaf_payload()).replace('"age_s": 0.5', '"age_s": NaN').encode(),
                 "not valid JSON", id="nan"),
    pytest.param(b"[1, 2, 3]", "object", id="top-level-list"),
    pytest.param(b"\xff\xfe{}", "UTF-8", id="not-utf8"),
]


@pytest.mark.parametrize("body, why", INVALID)
def test_strict_validation_rejects(body, why):
    with pytest.raises(LeafError, match=why):
        parse_payload(body)


def test_the_firmware_payload_passes_validation_in_every_state():
    assert parse_payload(json.dumps(leaf_payload(depth=7.3)).encode())["depth_cm"] == 7.3
    node = logic.LeafNode(board="Raspberry Pi Pico 2 W with RP2350", boot_id="ffffffff",
                          dry_distance_cm=120.0, mm_per_tip=0.3)
    node.tick(0, "boot+0", 0)
    node.tick(20_000, "boot+0", 0)                    # rain wires touching
    node.measure([-2] * 5, 20_000)                    # sensor unplugged
    payload = parse_payload(json.dumps(node.payload(21_000)).encode())
    assert payload["depth_cm"] is None
    assert payload["health"]["distance"] == "no_signal"
    assert payload["health"]["rain_switch"] == "stuck_closed"


# --- Freshness, staleness and replays -------------------------------------------------

def test_live_then_stale_then_fallback_as_the_leaf_goes_quiet(tmp_path):
    clock = Clock()
    fetch = ScriptedLeaf(leaf_payload(depth=6.0, seq=1))
    adapter = bench(fetch, tmp_path, clock)
    first = node_reading(adapter.read_all("normal", 0.0))
    assert (first["source"], first["quality_flag"]) == ("hardware", "estimated")

    fetch.answers = [LeafError("no complete answer within 0.5 s")]
    clock.t += 14                                     # still inside the 15 s freshness window
    assert node_reading(adapter.read_all("normal", 0.0))["quality_flag"] == "estimated"
    clock.t += 10                                     # 24 s: stale, the last value re-used
    stale = node_reading(adapter.read_all("normal", 0.0))
    assert (stale["source"], stale["quality_flag"]) == ("hardware", "stale")
    assert stale["water_level"] == first["water_level"]
    assert adapter.state == "stale"
    clock.t += 40                                     # 64 s: past the stale limit
    gone = node_reading(adapter.read_all("normal", 0.0))
    assert gone["source"] == "demo" and gone["quality_flag"] == "missing"
    assert adapter.state == "fallback"


def test_the_same_measurement_served_again_does_not_count_as_new(tmp_path):
    clock = Clock()
    adapter = bench(ScriptedLeaf(leaf_payload(depth=6.0, seq=5)), tmp_path, clock)
    adapter.read_all("normal", 0.0)
    clock.t += 20                                     # the Pico keeps serving seq 5
    assert node_reading(adapter.read_all("normal", 0.0))["quality_flag"] == "stale"
    assert adapter.last_error is None


def test_a_replayed_older_sequence_number_is_rejected(tmp_path):
    clock = Clock()
    fetch = ScriptedLeaf(leaf_payload(depth=6.0, seq=9))
    adapter = bench(fetch, tmp_path, clock)
    adapter.read_all("normal", 0.0)
    fetch.answers = [leaf_payload(depth=0.0, seq=3)]
    clock.t += 2
    reading = node_reading(adapter.read_all("normal", 0.0))
    assert "went back" in adapter.last_error
    assert reading["water_level"] == pytest.approx(depth_level("river", 6.0, make_config()),
                                                   abs=0.001)


def test_a_restarted_leaf_is_accepted_but_its_old_session_is_not(tmp_path):
    clock = Clock()
    fetch = ScriptedLeaf(leaf_payload(depth=6.0, seq=40, boot_id="aaaaaaaa"))
    adapter = bench(fetch, tmp_path, clock)
    adapter.read_all("normal", 0.0)
    fetch.answers = [leaf_payload(depth=2.0, seq=1, boot_id="bbbbbbbb")]   # rebooted
    clock.t += 2
    adapter.read_all("normal", 0.0)
    assert adapter.last_error is None
    fetch.answers = [leaf_payload(depth=9.0, seq=41, boot_id="aaaaaaaa")]  # an old answer
    clock.t += 2
    reading = node_reading(adapter.read_all("normal", 0.0))
    assert "earlier start-up" in adapter.last_error
    assert reading["water_level"] == pytest.approx(depth_level("river", 2.0, make_config()),
                                                   abs=0.001)


def test_an_answer_that_is_already_old_is_not_fresh(tmp_path):
    adapter = bench(ScriptedLeaf(leaf_payload(depth=6.0, age_s=40.0)), tmp_path)
    assert adapter.probe() is False                   # valid, but measured 40 s ago
    reading = node_reading(adapter.read_all("normal", 0.0))
    assert (reading["source"], reading["quality_flag"]) == ("hardware", "stale")


def test_a_leaf_that_never_answered_is_never_hardware(tmp_path):
    adapter = bench(ScriptedLeaf(LeafError("could not reach the leaf: refused")), tmp_path)
    assert adapter.probe() is False
    assert adapter.state == "waiting"
    for _ in range(3):
        assert all(r["source"] != "hardware" for r in adapter.read_all("flood", 0.0))


# --- Water level ----------------------------------------------------------------

def test_the_flood_level_is_where_the_engine_turns_critical():
    assert _water_sub(FLOOD_LEVEL_M) == pytest.approx(80.0)     # the CRITICAL band edge
    assert _water_sub(MAX_LEVEL_M) == pytest.approx(100.0)


def test_the_depth_scale_runs_from_the_dry_baseline_to_the_flood_depth():
    config = make_config(dry_depth_cm=0.5, flood_depth_cm=10.5)
    dry = _water_level_proxy("river", 0.0)
    assert depth_level("river", 0.0, config) == dry
    assert depth_level("river", 0.5, config) == dry
    assert depth_level("river", 5.5, config) == pytest.approx((dry + FLOOD_LEVEL_M) / 2)
    assert depth_level("river", 10.5, config) == pytest.approx(FLOOD_LEVEL_M)
    assert depth_level("river", 40.0, config) == MAX_LEVEL_M
    assert depth_level("urban", 0.0, config) == _water_level_proxy("urban", 0.0)


def test_rain_goes_through_the_same_proxy_as_the_recorded_event_replay():
    assert history_adapter._water_level_proxy is api_adapter._water_level_proxy
    payload = leaf_payload(depth=0.0, tips=40)          # 40 x 0.2794 = 11.18 mm today
    level, used = leaf_water_level("river", payload, make_config(), "2026-12-15")
    assert level == pytest.approx(_water_level_proxy("river", 11.18))
    assert used == "rain"


def test_water_level_is_the_larger_of_rain_and_depth():
    wet = leaf_payload(depth=8.0, tips=40)
    level, used = leaf_water_level("river", wet, make_config(), "2026-12-15")
    assert used == "depth"
    assert level == pytest.approx(depth_level("river", 8.0, make_config()))
    no_depth = leaf_payload(depth=0.0, tips=40, distance_cm=None, depth_cm=None)
    no_depth["health"]["distance"] = "no_echo"
    level, used = leaf_water_level("river", no_depth, make_config(), "2026-12-15")
    assert used == "rain"


def test_todays_rain_only_counts_if_the_leaf_agrees_what_today_is():
    yesterday = leaf_payload(depth=0.0, tips=40, day="2026-12-14")
    level, _ = leaf_water_level("river", yesterday, make_config(), "2026-12-15")
    assert level == _water_level_proxy("river", 0.0)
    no_clock = leaf_payload(depth=0.0, tips=40, day="boot+0")
    level, _ = leaf_water_level("river", no_clock, make_config(), "2026-12-15")
    assert level == pytest.approx(_water_level_proxy("river", 11.18))


# --- The mesh around the leaf ----------------------------------------------------

class FakeApi:
    source = "api"

    def __init__(self):
        self.calls = 0
        self.fail = False

    def read_all(self, scenario="none", tick=0.0):
        self.calls += 1
        if self.fail:
            raise ApiUnavailable("offline")
        return [dict(r, source="api", is_simulated=True, quality_flag="estimated", scenario="observed")
                for r in SimulatedAdapter(demo=True).read_all("normal", 0.0)]

    def cleanup(self):
        pass


def test_the_live_api_is_asked_once_a_minute_while_the_leaf_is_polled_every_time(tmp_path):
    clock, api = Clock(), FakeApi()
    fetch = ScriptedLeaf(leaf_payload(depth=1.0, seq=1))
    adapter = LeafNodeAdapter(make_config(), api, fetch_body=fetch, clock=clock,
                              status_path=tmp_path / "s.json", today=lambda: "2026-12-15")
    assert adapter.poll_interval_s == 2.0
    for seq in range(2, 33):                          # one minute of 2 s polls
        fetch.answers = [leaf_payload(depth=1.0, seq=seq)]
        readings = adapter.read_all("normal", 0.0)
        clock.t += 2
    assert api.calls == 2                             # at t=0 and t=60
    assert node_reading(readings)["source"] == "hardware"
    api.fail = True
    clock.t += 60
    fetch.answers = [leaf_payload(depth=1.0, seq=99)]
    readings = adapter.read_all("normal", 0.0)
    assert {r["quality_flag"] for r in readings if r["node_id"] != NODE} == {"stale"}
    assert node_reading(readings)["quality_flag"] == "estimated"


def test_a_live_api_that_never_answers_leaves_a_labelled_simulation(tmp_path):
    api = FakeApi()
    api.fail = True
    adapter = LeafNodeAdapter(make_config(), api, fetch_body=ScriptedLeaf(leaf_payload()),
                              clock=Clock(), status_path=tmp_path / "s.json")
    readings = adapter.read_all("normal", 0.0)
    assert {r["source"] for r in readings if r["node_id"] != NODE} == {"simulation"}
    assert node_reading(readings)["source"] == "hardware"


# --- Status for the dashboard ----------------------------------------------------

def test_each_poll_writes_a_status_for_the_dashboard(tmp_path):
    adapter = bench(ScriptedLeaf(leaf_payload(depth=6.0, tips=3)), tmp_path)
    adapter.read_all("normal", 0.0)
    status = json.loads((tmp_path / "leaf_status.json").read_text())
    assert status["state"] == "live" and status["node_id"] == NODE
    assert status["address"] == "127.0.0.1:9"
    assert status["reading"]["tips_total"] == 3
    assert status["water_from"] == "depth"
    assert status["last_reading_utc"]


def test_a_status_that_cannot_be_written_does_not_stop_the_engine(tmp_path):
    adapter = LeafNodeAdapter(make_config(), SimulatedAdapter(demo=True),
                              fetch_body=ScriptedLeaf(leaf_payload()), clock=Clock(),
                              status_path=tmp_path / "missing-folder" / "status.json")
    assert len(adapter.read_all("normal", 0.0)) == 20


# --- Configuration ----------------------------------------------------------------

def test_the_committed_config_has_a_leaf_section_with_no_address_yet():
    raw = json.loads((ROOT / "data" / "sensor_config.json").read_text())
    assert raw["leaf_node"]["address"] == ""
    assert raw["leaf_node"]["node_id"] in NODES_BY_ID
    config, reason = load_config(ROOT / "data" / "sensor_config.json")
    assert config is None and "address" in reason


def test_a_complete_config_loads(tmp_path):
    path = tmp_path / "sensor_config.json"
    path.write_text(json.dumps({"leaf_node": {
        "address": "192.168.1.50", "node_id": "RIVER-LEA", "dry_depth_cm": 1,
        "flood_depth_cm": 12}}))
    config, reason = load_config(path)
    assert reason == "ok"
    assert (config.host, config.port, config.node_id) == ("192.168.1.50", 80, "RIVER-LEA")
    assert (config.dry_depth_cm, config.flood_depth_cm) == (1.0, 12.0)
    assert (config.timeout_s, config.fresh_s, config.stale_s) == (2.0, 15.0, 60.0)


@pytest.mark.parametrize("leaf, why", [
    ({"address": "http://192.168.1.50/reading"}, "address"),
    ({"address": "192.168.1.50:99999"}, "address"),
    ({"address": "192.168.1.50", "node_id": "NOWHERE"}, "node_id"),
    ({"address": "192.168.1.50", "flood_depth_cm": 0}, "flood_depth_cm"),
    ({"address": "192.168.1.50", "dry_depth_cm": 12, "flood_depth_cm": 10}, "flood_depth_cm"),
    ({"address": "192.168.1.50", "timeout_seconds": "2"}, "timeout_seconds"),
    ({"address": "192.168.1.50", "fresh_seconds": 120, "stale_seconds": 60}, "stale_seconds"),
    ({"address": 5}, "address"),
])
def test_an_unusable_config_is_reported_not_raised(tmp_path, leaf, why):
    section = {"node_id": NODE, "dry_depth_cm": 0.5, "flood_depth_cm": 10.0}
    section.update(leaf)
    path = tmp_path / "sensor_config.json"
    path.write_text(json.dumps({"leaf_node": section}))
    config, reason = load_config(path)
    assert config is None and why in reason


@pytest.mark.parametrize("raw", ["{not json", "[]", "null", '{"leaf_node": 3}'])
def test_a_broken_config_file_is_reported_not_raised(tmp_path, raw):
    path = tmp_path / "sensor_config.json"
    path.write_text(raw)
    config, reason = load_config(path)
    assert config is None and reason


def test_a_missing_config_file_means_no_leaf(tmp_path):
    assert load_config(tmp_path / "absent.json")[0] is None
