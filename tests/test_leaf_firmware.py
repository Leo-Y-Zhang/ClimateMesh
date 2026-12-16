"""The leaf node's firmware (firmware/leaf_node/) checked under CPython.

``leaf_logic.py`` imports nothing but ``json``, so these tests run exactly the
code the Pico runs. ``leaf_hw.py`` (pins, Wi-Fi, clock, socket) is loaded with
stand-ins for MicroPython's ``machine``, ``network``, ``ntptime`` and ``time``
modules: that proves its control flow and its calls into the logic, though not
the electronics, which only the real parts can.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import socket
import sys
import time
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

FIRMWARE = Path(__file__).resolve().parent.parent / "firmware" / "leaf_node"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


logic = _load("leaf_logic_under_test", FIRMWARE / "leaf_logic.py")

# MicroPython's ticks_ms() wraps at 2**30 ms on the RP2040/RP2350; this is the
# documented ticks_diff() arithmetic for that period.
PERIOD = 1 << 30


def micropython_ticks_diff(a: int, b: int) -> int:
    return ((a - b + PERIOD // 2) & (PERIOD - 1)) - PERIOD // 2


def echo_for(cm: float, air_temp_c: float = 15.0) -> int:
    """The round-trip echo time (us) a target ``cm`` away produces."""
    return round(cm * 2 / logic.sound_cm_per_us(air_temp_c))


# --- Distance ----------------------------------------------------------------

def test_an_echo_time_is_converted_to_a_one_way_distance():
    # 343.42 m/s at 20 C: a target 100 cm away echoes after 5823.8 us.
    assert logic.echo_to_cm(5823.8, air_temp_c=20.0) == pytest.approx(100.0, abs=0.01)
    # Colder air carries sound more slowly, so the same echo is a nearer target.
    assert logic.echo_to_cm(5823.8, air_temp_c=0.0) < 100.0


def test_median_of_odd_and_even_counts():
    assert logic.median([3, 1, 2]) == 2
    assert logic.median([4, 1, 3, 2]) == 2.5


def test_the_median_ignores_one_wild_ping():
    echoes = [echo_for(50.0), echo_for(50.4), echo_for(12.0), echo_for(49.8), echo_for(50.1)]
    distance, status, good = logic.filter_distance(echoes)
    assert status == "ok" and good == 5
    assert distance == pytest.approx(50.0, abs=0.15)


@pytest.mark.parametrize("echoes, status", [
    pytest.param([-2, -2, -2, echo_for(40), echo_for(40)], "no_signal", id="sensor-silent"),
    pytest.param([-1, -1, -1, echo_for(40), echo_for(40)], "no_echo", id="nothing-reflected"),
    pytest.param([echo_for(1.5)] * 3 + [echo_for(40)] * 2, "too_close", id="blind-zone"),
    pytest.param([echo_for(450)] * 3 + [echo_for(40)] * 2, "too_far", id="beyond-range"),
    pytest.param([], "no_signal", id="no-pings"),
])
def test_a_measurement_most_pings_disagree_with_is_rejected(echoes, status):
    distance, got, good = logic.filter_distance(echoes, min_cm=3.0, max_cm=400.0)
    assert distance is None
    assert got == status
    assert good == sum(1 for e in echoes if e == echo_for(40))


def test_half_the_pings_is_not_a_majority():
    distance, status, good = logic.filter_distance([echo_for(40)] * 2 + [-2] * 2)
    assert (distance, status, good) == (None, "no_signal", 2)


def test_depth_is_the_dry_baseline_minus_the_distance():
    assert logic.depth_cm(50.0, 42.5) == 7.5
    assert logic.depth_cm(50.0, 51.0) == 0.0      # a little further than dry: still dry
    assert logic.depth_cm(50.0, None) is None     # no distance, no depth


# --- Rain: debounce ------------------------------------------------------------

def test_closures_within_half_a_second_of_a_tip_are_bounces():
    debouncer = logic.TipDebouncer(min_gap_ms=500)
    counted = [debouncer.closure(t) for t in (1000, 1003, 1010, 1499, 1500, 2600)]
    assert counted == [True, False, False, False, True, True]
    assert (debouncer.tips, debouncer.ignored) == (3, 3)


def test_debounce_survives_the_pico_tick_counter_wrapping():
    debouncer = logic.TipDebouncer(500, micropython_ticks_diff)
    assert debouncer.closure(PERIOD - 100)
    assert not debouncer.closure(50)      # 150 ms later, across the wrap: a bounce
    assert debouncer.closure(450)         # 550 ms later: a real tip


def test_a_tip_after_a_very_long_dry_spell_is_counted():
    # After more than half the tick period (about six days) ticks_diff goes
    # negative. That is a long gap, not a bounce.
    debouncer = logic.TipDebouncer(500, micropython_ticks_diff)
    assert debouncer.closure(0)
    assert debouncer.closure(PERIOD // 2 + 10)
    assert debouncer.tips == 2


# --- Rain: windows -------------------------------------------------------------

def test_rain_in_the_last_hour_and_today():
    rain = logic.RainCounter(mm_per_tip=0.25)
    rain.update(4, 0, "2026-12-15")            # four tips in minute 0
    rain.update(8, 30 * 60, "2026-12-15")      # four more in minute 30
    assert rain.last_60min_mm() == pytest.approx(2.0)
    assert rain.today_mm() == pytest.approx(2.0)
    rain.update(8, 61 * 60, "2026-12-15")      # minute 61: the first four are over an hour old
    assert rain.last_60min_mm() == pytest.approx(1.0)
    assert rain.today_mm() == pytest.approx(2.0)
    rain.update(9, 62 * 60, "2026-12-16")      # after midnight today starts again
    assert rain.today_mm() == pytest.approx(0.25)
    assert rain.last_60min_mm() == pytest.approx(1.25)
    rain.update(9, 200 * 60, "2026-12-16")     # a quiet two hours empties the hour
    assert rain.last_60min_mm() == 0
    assert rain.tips_total == 9


def test_rain_counted_before_the_clock_was_set_stays_in_today():
    rain = logic.RainCounter(mm_per_tip=0.2794)
    rain.update(3, 60, "boot+0")
    rain.update(3, 120, "2026-12-15")          # the clock has just been set
    assert rain.today_mm() == pytest.approx(3 * 0.2794)
    rain.update(3, 180, "2026-12-16")
    assert rain.today_mm() == 0


def test_without_a_clock_today_restarts_every_24_hours_of_uptime():
    rain = logic.RainCounter(mm_per_tip=1.0)
    rain.update(5, 100, "boot+0")
    rain.update(6, 86_400 + 100, "boot+1")
    assert rain.today_mm() == 1.0


def test_memory_stays_fixed_in_a_downpour():
    rain = logic.RainCounter(mm_per_tip=0.2794)
    for minute in range(500):
        rain.update(minute * 40, minute * 60, "2026-12-15")
    assert len(rain._buckets) == 60
    assert rain.last_60min_mm() == pytest.approx(60 * 40 * 0.2794)


# --- Clock -------------------------------------------------------------------

def test_uk_summer_time_matches_the_tz_database_every_hour():
    london = ZoneInfo("Europe/London")
    t = datetime(2025, 1, 1, tzinfo=timezone.utc)
    while t < datetime(2029, 1, 1, tzinfo=timezone.utc):
        expected = int(t.astimezone(london).utcoffset().total_seconds())
        assert logic.uk_offset_s(t.year, t.month, t.day, t.hour) == expected, t
        t += timedelta(hours=1)


def test_london_day_turns_over_at_london_midnight():
    summer = int(datetime(2026, 7, 1, 23, 30, tzinfo=timezone.utc).timestamp())
    winter = int(datetime(2026, 12, 15, 23, 30, tzinfo=timezone.utc).timestamp())
    assert logic.london_day(summer, time.gmtime) == "2026-07-02"   # 00:30 BST
    assert logic.london_day(winter, time.gmtime) == "2026-12-15"   # 23:30 GMT


# --- HTTP ----------------------------------------------------------------------

@pytest.mark.parametrize("request_bytes, status", [
    (b"GET /reading HTTP/1.1\r\nHost: leaf\r\n\r\n", 200),
    (b"GET /reading?x=1 HTTP/1.0\r\n\r\n", 200),
    (b"GET / HTTP/1.1\r\n\r\n", 404),
    (b"GET /favicon.ico HTTP/1.1\r\n\r\n", 404),
    (b"POST /reading HTTP/1.1\r\n\r\n", 405),
    (b"\x16\x03\x01\x02\x00", 400),
    (b"", 400),
])
def test_only_get_reading_is_served(request_bytes, status):
    assert logic.route(request_bytes) == status


def test_the_reading_is_served_as_json_with_its_exact_length():
    raw = logic.respond(b"GET /reading HTTP/1.1\r\n\r\n", lambda: {"seq": 1})
    head, body = raw.split(b"\r\n\r\n", 1)
    lines = head.decode().split("\r\n")
    assert lines[0] == "HTTP/1.0 200 OK"
    assert "Content-Type: application/json" in lines
    assert f"Content-Length: {len(body)}" in lines
    assert "Connection: close" in lines
    assert json.loads(body) == {"seq": 1}


def test_an_error_never_builds_a_reading():
    built = []
    raw = logic.respond(b"DELETE /reading HTTP/1.1\r\n\r\n", lambda: built.append(1))
    assert raw.startswith(b"HTTP/1.0 405 Method Not Allowed\r\n")
    assert json.loads(raw.split(b"\r\n\r\n", 1)[1])["error"] == "Method Not Allowed"
    assert built == []


# --- The node as a whole ---------------------------------------------------------

def make_node(**overrides):
    settings = dict(board="Raspberry Pi Pico W with RP2040", boot_id="0a1b2c3d",
                    dry_distance_cm=50.0, mm_per_tip=0.2794)
    settings.update(overrides)
    return logic.LeafNode(**settings)


def test_each_measurement_is_a_numbered_snapshot():
    node = make_node()
    node.tick(0, "2026-12-15", 1)
    node.measure([echo_for(40.0)] * 5, 1000, clock="ntp", rssi=-60)
    reading = node.payload(1500)
    assert reading["schema"] == 1 and reading["seq"] == 1
    assert reading["distance_cm"] == pytest.approx(40.0, abs=0.1)
    assert reading["depth_cm"] == pytest.approx(10.0, abs=0.1)
    assert (reading["uptime_s"], reading["age_s"]) == (1, 0.5)
    assert reading["health"] == {
        "distance": "ok", "pings_valid": 5, "pings": 5, "rain_switch": "ok",
        "bounces_ignored": 0, "clock": "ntp", "wifi_rssi": -60}
    node.measure([echo_for(40.0)] * 5, 3000)
    assert node.payload(3000)["seq"] == 2


def test_tips_wait_for_the_next_snapshot():
    node = make_node()
    node.tick(0, "2026-12-15", 1)
    node.measure([echo_for(40.0)] * 5, 0)
    node.debouncer.closure(100)
    node.tick(200, "2026-12-15", 1)
    assert node.payload(300)["tips_total"] == 0      # the served snapshot is unchanged
    node.measure([echo_for(40.0)] * 5, 2000)
    reading = node.payload(2000)
    assert reading["tips_total"] == 1
    assert reading["rain_today_mm"] == pytest.approx(0.28)
    assert reading["rain_day"] == "2026-12-15"


def test_a_failed_measurement_has_no_distance_and_says_why():
    node = make_node()
    node.tick(0, "boot+0", 1)
    node.measure([-2] * 5, 0)
    reading = node.payload(0)
    assert reading["distance_cm"] is None and reading["depth_cm"] is None
    assert reading["health"]["distance"] == "no_signal"
    assert reading["health"]["pings_valid"] == 0


def test_rain_wires_touching_each_other_are_reported():
    node = make_node()
    node.tick(0, "boot+0", 0)                         # the switch reads closed
    node.tick(9000, "boot+0", 0)
    node.measure([echo_for(40.0)] * 5, 9000)
    assert node.payload(9000)["health"]["rain_switch"] == "ok"
    node.tick(10_500, "boot+0", 0)
    node.measure([echo_for(40.0)] * 5, 10_500)
    assert node.payload(10_500)["health"]["rain_switch"] == "stuck_closed"
    node.tick(11_000, "boot+0", 1)
    node.measure([echo_for(40.0)] * 5, 11_000)
    assert node.payload(11_000)["health"]["rain_switch"] == "ok"


def test_a_payload_is_small_plain_json():
    node = make_node()
    node.tick(0, "2026-12-15", 1)
    node.measure([echo_for(40.0)] * 5, 0, clock="ntp", rssi=-71)
    text = json.dumps(node.payload(0))
    assert text.isascii() and len(text) < 1024


# --- MicroPython compatibility guards -----------------------------------------

def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.add(node.module)
    return names


def test_the_logic_imports_nothing_but_json():
    assert _imports(FIRMWARE / "leaf_logic.py") == {"json"}


def test_the_firmware_imports_only_micropython_modules():
    micropython = {"binascii", "gc", "json", "machine", "network", "ntptime", "os",
                   "socket", "time", "config", "leaf_logic", "leaf_hw"}
    for name in ("leaf_hw.py", "main.py"):
        assert _imports(FIRMWARE / name) <= micropython, name


def test_every_setting_the_firmware_reads_is_in_the_example_config():
    used = {node.attr for node in ast.walk(ast.parse((FIRMWARE / "leaf_hw.py").read_text()))
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
            and node.value.id == "config"}
    example = ast.parse((FIRMWARE / "config.example.py").read_text())
    defined = {target.id for node in example.body if isinstance(node, ast.Assign)
               for target in node.targets}
    assert used and used <= defined


def test_the_example_config_holds_no_credentials():
    example = ast.parse((FIRMWARE / "config.example.py").read_text())
    values = {target.id: node.value.value for node in example.body
              if isinstance(node, ast.Assign) for target in node.targets
              if isinstance(node.value, ast.Constant)}
    assert values["WIFI_SSID"] == "" and values["WIFI_PASSWORD"] == ""


# --- The hardware layer, with stand-ins for the Pico's modules ----------------

class FakePin:
    OUT, IN, PULL_UP, IRQ_FALLING = "out", "in", "pull_up", "falling"
    made: dict = {}

    def __init__(self, pin_id, mode=None, pull=None, *, value=None):
        self.id, self.mode, self.pull = pin_id, mode, pull
        self.level = 1 if value is None else value
        self.history: list[int] = []
        self.handler = self.trigger = None
        FakePin.made[pin_id] = self

    def value(self, level=None):
        if level is None:
            return self.level
        self.level = level
        self.history.append(level)

    def on(self):
        self.value(1)

    def off(self):
        self.value(0)

    def toggle(self):
        self.value(0 if self.level else 1)

    def irq(self, handler=None, trigger=None):
        self.handler, self.trigger = handler, trigger


class FakeWLAN:
    PM_NONE = 0xA11140
    joins_needed = 1                  # isconnected() polls before it reports True
    first_status = 3

    def __init__(self, *args):
        self.calls: list = []
        self.polls = 0
        FakeWLAN.last = self

    def active(self, on):
        self.calls.append(("active", on))

    def config(self, **settings):
        self.calls.append(("config", settings))

    def connect(self, ssid, password):
        self.calls.append(("connect", ssid))

    def disconnect(self):
        self.calls.append(("disconnect",))

    def isconnected(self):
        self.polls += 1
        return self.polls > FakeWLAN.joins_needed

    def status(self, what=None):
        return -58 if what == "rssi" else FakeWLAN.first_status

    def ipconfig(self, what):
        return ("192.168.1.50", "255.255.255.0")


@pytest.fixture
def hw(monkeypatch):
    """leaf_hw.py imported with MicroPython stand-ins; returns (module, fakes)."""
    FakePin.made = {}
    FakeWLAN.joins_needed, FakeWLAN.first_status = 1, 3
    clock = {"ms": 0}
    echoes: list[int] = []

    machine = types.ModuleType("machine")
    machine.Pin = FakePin
    machine.time_pulse_us = lambda pin, level, timeout: echoes.pop(0) if echoes else -2
    machine.reset = lambda: None
    network = types.ModuleType("network")
    network.WLAN = FakeWLAN
    network.STAT_WRONG_PASSWORD, network.STAT_NO_AP_FOUND, network.STAT_CONNECT_FAIL = -3, -2, -1
    network.country = lambda code: None
    network.hostname = lambda name: None
    ntptime = types.ModuleType("ntptime")
    ntptime.settime = lambda: None
    fake_time = types.ModuleType("time")
    fake_time.ticks_ms = lambda: clock["ms"]
    fake_time.ticks_diff = micropython_ticks_diff
    fake_time.sleep = lambda s: clock.__setitem__("ms", clock["ms"] + int(s * 1000))
    fake_time.sleep_ms = lambda ms: clock.__setitem__("ms", clock["ms"] + ms)
    fake_time.sleep_us = lambda us: None
    fake_time.time = time.time
    fake_time.gmtime = time.gmtime
    config = _load("config", FIRMWARE / "config.example.py")
    config.WIFI_SSID = "test-network"

    for name, module in (("machine", machine), ("network", network), ("ntptime", ntptime),
                         ("config", config), ("leaf_logic", logic)):
        monkeypatch.setitem(sys.modules, name, module)
    real_time = sys.modules["time"]
    sys.modules["time"] = fake_time      # only while leaf_hw imports it
    try:
        module = _load("leaf_hw_under_test", FIRMWARE / "leaf_hw.py")
    finally:
        sys.modules["time"] = real_time
    return module, types.SimpleNamespace(clock=clock, echoes=echoes, ntptime=ntptime,
                                         config=config)


def test_the_pins_follow_the_config(hw):
    module, fakes = hw
    config = fakes.config
    trig, echo, rain = (FakePin.made[config.TRIG_PIN], FakePin.made[config.ECHO_PIN],
                        FakePin.made[config.RAIN_PIN])
    assert (trig.mode, echo.mode) == (FakePin.OUT, FakePin.IN)
    assert (rain.mode, rain.pull) == (FakePin.IN, FakePin.PULL_UP)
    assert rain.trigger == FakePin.IRQ_FALLING and rain.handler is not None
    assert "LED" in FakePin.made


def test_a_round_of_pings_triggers_the_sensor_each_time(hw):
    module, fakes = hw
    fakes.echoes.extend([echo_for(30.0)] * fakes.config.PINGS)
    assert module.read_echoes() == [echo_for(30.0)] * fakes.config.PINGS
    trig = FakePin.made[fakes.config.TRIG_PIN]
    assert trig.history == [1, 0] * fakes.config.PINGS


def test_the_rain_interrupt_counts_debounced_tips(hw):
    module, fakes = hw
    handler = FakePin.made[fakes.config.RAIN_PIN].handler
    for ms in (1000, 1004, 1700, 1702, 5000):
        fakes.clock["ms"] = ms
        handler(FakePin.made[fakes.config.RAIN_PIN])
    assert (module.node.debouncer.tips, module.node.debouncer.ignored) == (3, 2)


def test_serve_answers_a_real_socket_then_hangs_up(hw):
    module, fakes = hw
    module.node.tick(0, "2026-12-15", 1)
    module.node.measure([echo_for(45.0)] * 5, 0, clock="ntp", rssi=-58)
    pico_side, hub_side = socket.socketpair()
    hub_side.sendall(b"GET /reading HTTP/1.1\r\nHost: leaf\r\n\r\n")
    module.serve(pico_side, 1200)
    response = b""
    while chunk := hub_side.recv(4096):
        response += chunk
    hub_side.close()
    head, body = response.split(b"\r\n\r\n", 1)
    assert head.startswith(b"HTTP/1.0 200 OK")
    reading = json.loads(body)
    assert reading["seq"] == 1 and reading["age_s"] == 1.2
    assert reading["depth_cm"] == pytest.approx(5.0, abs=0.1)
    assert FakePin.made["LED"].history[-2:] == [1, 0]      # blinked for the request


def test_joining_wifi_retries_and_says_why(hw, capsys):
    module, fakes = hw
    FakeWLAN.joins_needed, FakeWLAN.first_status = 25, -3     # wrong password, then fixed
    wlan = module.join_wifi()
    assert wlan.isconnected()
    assert ("config", {"pm": FakeWLAN.PM_NONE}) in wlan.calls
    assert [c for c in wlan.calls if c[0] == "connect"] == [("connect", "test-network")] * 2
    assert "wrong password" in capsys.readouterr().out


def test_no_clock_server_is_not_fatal(hw):
    module, fakes = hw

    def no_reply():
        raise OSError("timed out")

    fakes.ntptime.settime = no_reply
    assert module.sync_clock() is False
    fakes.ntptime.settime = lambda: None
    assert module.sync_clock() is True


def test_today_is_a_london_date_once_the_clock_is_set(hw):
    module, fakes = hw
    assert module.today(False, 3 * 86_400_000 + 5) == "boot+3"
    assert module.today(True, 0) == logic.london_day(time.time(), time.gmtime)


def test_uptime_keeps_counting_across_the_tick_wrap(hw):
    module, fakes = hw
    fakes.clock["ms"] = PERIOD - 1000
    uptime = module.Uptime()
    fakes.clock["ms"] = 500                   # 1.5 s later, after the wrap
    assert uptime.ms() == 1500
