"""Stand-ins for the Pico's MicroPython modules, shared by the leaf node tests.

``load_leaf_hw`` imports firmware/leaf_node/leaf_hw.py with fake ``machine``,
``network``, ``ntptime`` and ``time`` modules, so its control flow runs under
CPython. The pins and radio are fakes: this proves the code around the
electronics, not the electronics.
"""

from __future__ import annotations

import importlib.util
import sys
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
    joins_needed = 1                  # isconnected() polls before it reports True
    first_status = 3

    def __init__(self, *args):
        self.calls: list = []
        self.polls = 0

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


def load_leaf_hw(monkeypatch):
    """Import leaf_hw.py with MicroPython stand-ins; returns (module, fakes)."""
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
    config = load_module("config", FIRMWARE / "config.example.py")
    config.WIFI_SSID = "test-network"

    for name, module in (("machine", machine), ("network", network), ("ntptime", ntptime),
                         ("config", config), ("leaf_logic", logic)):
        monkeypatch.setitem(sys.modules, name, module)
    real_time = sys.modules["time"]
    sys.modules["time"] = fake_time      # only while leaf_hw imports it
    try:
        module = load_module("leaf_hw_under_test", FIRMWARE / "leaf_hw.py")
    finally:
        sys.modules["time"] = real_time
    return module, types.SimpleNamespace(clock=clock, echoes=echoes, ntptime=ntptime,
                                         config=config)
