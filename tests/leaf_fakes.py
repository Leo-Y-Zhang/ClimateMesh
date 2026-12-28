"""Stand-ins for the Pico's MicroPython modules, shared by the leaf node tests.

``load_leaf_hw`` imports firmware/leaf_node/leaf_hw.py with fake ``machine``,
``network``, ``ntptime`` and ``time`` modules, so its control flow runs under
CPython. The pins and radio are fakes: this proves the code around the
electronics, not the electronics.
"""

from __future__ import annotations

import importlib.util
import os
import socket
import sys
import threading
import time
import types
from pathlib import Path

FIRMWARE = Path(__file__).resolve().parent.parent / "firmware" / "leaf_node"

# MicroPython's ticks_ms() wraps at 2**30 ms on the RP2040/RP2350; this is the
# documented ticks_diff() arithmetic for that period.
PERIOD = 1 << 30


def micropython_ticks_diff(a: int, b: int) -> int:
    return ((a - b + PERIOD // 2) & (PERIOD - 1)) - PERIOD // 2


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


logic = load_module("leaf_logic_under_test", FIRMWARE / "leaf_logic.py")
diary = load_module("leaf_diary_under_test", FIRMWARE / "leaf_diary.py")


def echo_for(cm: float, air_temp_c: float = 15.0) -> int:
    """The round-trip echo time (microseconds) a target ``cm`` away produces."""
    return round(cm * 2 / logic.sound_cm_per_us(air_temp_c))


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
    in_reach = True                   # is there a network to join?
    first_status = 3

    def __init__(self, *args):
        self.calls: list = []

    def active(self, on):
        self.calls.append(("active", on))

    def config(self, **settings):
        self.calls.append(("config", settings))

    def connect(self, ssid, password):
        self.calls.append(("connect", ssid))

    def disconnect(self):
        self.calls.append(("disconnect",))

    def isconnected(self):
        return FakeWLAN.in_reach and any(call[0] == "connect" for call in self.calls)

    def status(self, what=None):
        return -58 if what == "rssi" else FakeWLAN.first_status

    def ipconfig(self, what):
        return ("192.168.1.50", "255.255.255.0")


class FakeTimer:
    PERIODIC = "periodic"
    made: list = []

    def __init__(self, *, mode, period, callback):
        self.mode, self.period, self.callback, self.stopped = mode, period, callback, False
        FakeTimer.made.append(self)

    def deinit(self):
        self.stopped = True


class FakeWatchdog:
    made: list = []

    def __init__(self, *, timeout):
        self.timeout, self.fed = timeout, 0
        FakeWatchdog.made.append(self)

    def feed(self):
        self.fed += 1


class FakeServer:
    """The listening socket: each accept() takes 200 ms, or hands over a waiting client."""
    wait_ms = 200

    def __init__(self, clock):
        self.clock, self.waiting, self.closed = clock, [], False

    def accept(self):
        if self.waiting:
            return self.waiting.pop(0), ("192.168.1.2", 50000)
        self.clock["ms"] += self.wait_ms
        raise OSError("timed out")

    def close(self):
        self.closed = True


def load_leaf_hw(monkeypatch):
    """Import leaf_hw.py with MicroPython stand-ins; returns (module, fakes)."""
    FakePin.made = {}
    FakeTimer.made, FakeWatchdog.made = [], []
    FakeWLAN.in_reach, FakeWLAN.first_status = True, 3
    clock = {"ms": 0}
    registers: dict = {}
    echoes: list[int] = []

    # A real gc.collect() at every measurement takes long next to pandas and scikit-learn.
    no_gc = types.ModuleType("gc")
    no_gc.collect = lambda: None
    machine = types.ModuleType("machine")
    machine.Pin = FakePin
    machine.time_pulse_us = lambda pin, level, timeout: echoes.pop(0) if echoes else -2
    machine.reset = lambda: None
    machine.Timer, machine.WDT, machine.mem32 = FakeTimer, FakeWatchdog, registers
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
    config = load_module("config", FIRMWARE / "config.example.py")
    config.WIFI_SSID = "test-network"

    for name, module in (("gc", no_gc), ("machine", machine), ("network", network), ("ntptime", ntptime),
                         ("config", config), ("leaf_logic", logic), ("leaf_diary", diary)):
        monkeypatch.setitem(sys.modules, name, module)
    if not hasattr(os, "uname"):         # Windows
        monkeypatch.setattr(os, "uname", lambda: types.SimpleNamespace(machine="stand-in"),
                            raising=False)
        monkeypatch.setattr(os, "statvfs", lambda path: (4096, 4096, 640, 600), raising=False)
    real_time = sys.modules["time"]
    sys.modules["time"] = fake_time      # only while leaf_hw imports it
    try:
        module = load_module("leaf_hw_under_test", FIRMWARE / "leaf_hw.py")
    finally:
        sys.modules["time"] = real_time
    servers: list = []
    monkeypatch.setattr(module, "listen",
                        lambda: servers.append(FakeServer(clock)) or servers[-1])
    return module, types.SimpleNamespace(clock=clock, echoes=echoes, ntptime=ntptime,
                                         config=config, time=fake_time, servers=servers,
                                         registers=registers)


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
