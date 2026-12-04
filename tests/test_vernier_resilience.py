"""The Vernier path under the faults seen on the real Raspberry Pi 5 + GDX-WTHR.

Vernier's ``gdx`` helper reports a failed USB open by printing, not raising: it
returns with its (class-level) ``devices`` list empty, and every later
``read()`` prints "no device connected" and returns None. On the real Pi this
happened on some engine starts, so a run was labelled "hardware" while every
reading was simulated. These tests plant a stand-in that behaves that way.
"""
from __future__ import annotations

import signal
import sys
import types

import pytest

import run
from sensors import vernier_adapter as va
from sensors.vernier_adapter import VernierAdapter

SAMPLE = [3.2, 11.0, 12.5, 12.5, 81.0, 1003.0]
NODE = "CENTRAL-LDN"


class SilentGdx:
    """Behaves like Vernier's gdx: a failed open leaves ``devices`` empty."""

    devices: list = []
    opens_that_fail = 0
    reads: list = []
    log: list = []

    def open(self, connection="usb"):
        SilentGdx.log.append("open")
        if SilentGdx.opens_that_fail > 0:
            SilentGdx.opens_that_fail -= 1
            SilentGdx.devices = []
        else:
            SilentGdx.devices = ["GDX-WTHR"]

    def select_sensors(self, ids):
        SilentGdx.log.append("select")

    def start(self, period):
        SilentGdx.log.append("start")

    def read(self):
        if not SilentGdx.devices:
            return None
        return SilentGdx.reads.pop(0) if SilentGdx.reads else SAMPLE

    def stop(self):
        SilentGdx.log.append("stop")

    def close(self):
        SilentGdx.log.append("close")
        SilentGdx.devices = []


@pytest.fixture
def silent(monkeypatch):
    SilentGdx.devices, SilentGdx.reads, SilentGdx.log = [], [], []
    SilentGdx.opens_that_fail = 0
    package = types.ModuleType("gdx")
    helper = types.ModuleType("gdx.gdx")
    helper.gdx = SilentGdx
    package.gdx = helper
    monkeypatch.setitem(sys.modules, "gdx", package)
    monkeypatch.setitem(sys.modules, "gdx.gdx", helper)
    monkeypatch.setattr(va, "detect", lambda: {
        "any_physical_sensor_detected": True, "summary": "stand-in"})
    monkeypatch.setattr(VernierAdapter, "OPEN_RETRY_DELAY", 0.0)
    monkeypatch.setattr(VernierAdapter, "REOPEN_MIN_INTERVAL", 0.0)
    return SilentGdx


def _node(readings):
    return next(r for r in readings if r["node_id"] == NODE)


def test_an_open_that_registers_no_device_is_retried(silent):
    silent.opens_that_fail = 1
    adapter = VernierAdapter(hardware_node_id=NODE)
    assert adapter.hardware_ready is True
    assert adapter.source == "hardware"
    assert silent.log.count("open") == 2
    assert _node(adapter.read_all("none", 0.0))["source"] == "hardware"


def test_a_device_that_never_registers_is_not_called_hardware(silent):
    silent.opens_that_fail = 99
    adapter = VernierAdapter(hardware_node_id=NODE)
    assert adapter.hardware_ready is False
    assert adapter.source == "simulation"
    assert silent.log.count("open") == VernierAdapter.OPEN_ATTEMPTS
    r = _node(adapter.read_all("none", 0.0))
    assert r["source"] == "simulation" and r["quality_flag"] == "missing"


def test_repeated_failed_reads_reopen_the_device(silent):
    adapter = VernierAdapter(hardware_node_id=NODE)
    silent.devices = []          # the device drops off mid-run
    for _ in range(VernierAdapter.REOPEN_AFTER_FAILED_READS):
        assert _node(adapter.read_all("none", 0.0))["quality_flag"] == "missing"
    assert silent.log.count("open") == 2   # reopened once
    assert _node(adapter.read_all("none", 0.0))["source"] == "hardware"


def test_cleanup_closes_once(silent):
    adapter = VernierAdapter(hardware_node_id=NODE)
    adapter.cleanup()
    adapter.cleanup()
    assert silent.log.count("close") == 1


def test_engine_restores_ctrl_c_and_treats_sigterm_like_it(monkeypatch):
    raised = []
    monkeypatch.setattr(signal, "raise_signal", raised.append)
    old_int, old_term = signal.getsignal(signal.SIGINT), signal.getsignal(signal.SIGTERM)
    try:
        signal.signal(signal.SIGINT, signal.SIG_IGN)   # as a background job inherits it
        run.install_signal_handlers()
        assert signal.getsignal(signal.SIGINT) is signal.default_int_handler
        signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
        assert raised == [signal.SIGINT]
    finally:
        signal.signal(signal.SIGINT, old_int)
        signal.signal(signal.SIGTERM, old_term)
