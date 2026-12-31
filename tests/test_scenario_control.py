"""Tests that the demo-control file can only select a known scenario.

``data/demo_control.json`` is written by the dashboard and read back by the
engine, so the scenario name is a value that crosses a trust boundary on disk.
Both readers must treat it as untrusted: a name is honoured only when it is one
of ``SCENARIOS``, and anything else -- unknown name, wrong case, null, wrong
type, malformed file -- falls back to the caller's default instead of being
passed on. This mirrors the guard ``sensors/vernier_adapter.py`` already applies
to the configured hardware node id.
"""

from __future__ import annotations

import json

import pytest

import run
from dashboard import app as dashboard_app
from dashboard import leaf_panel
from sensors import leaf_adapter, vernier_adapter
from simulation.scenarios import SCENARIOS

# Values that must never come back out of the control file.
_REJECTED = [
    pytest.param("wipe_everything", id="unknown-name"),
    pytest.param("", id="empty-string"),
    pytest.param("NORMAL", id="wrong-case"),
    pytest.param("../../etc/passwd", id="path-shaped"),
    pytest.param(["flood"], id="list"),
    pytest.param({"nested": "flood"}, id="dict"),
    pytest.param(7, id="number"),
    pytest.param(None, id="null"),
]

# JSON that parses cleanly but whose top level is not an object, so there is no
# "scenario" key to look up at all. These are as unusable as a malformed file
# and must fall back the same way rather than crash the reader.
_NON_OBJECT_JSON = [
    pytest.param("5", id="bare-number"),
    pytest.param('"flood"', id="bare-string-naming-a-scenario"),
    pytest.param("null", id="bare-null"),
    pytest.param("[1, 2]", id="bare-list"),
    pytest.param("true", id="bare-bool"),
]


@pytest.fixture
def control_file(tmp_path, monkeypatch):
    """Point both readers at an isolated control file."""
    path = tmp_path / "demo_control.json"
    monkeypatch.setattr(run, "DEMO_CONTROL_PATH", path)
    monkeypatch.setattr(dashboard_app, "DEMO_CONTROL_PATH", path)
    return path


@pytest.mark.parametrize("scenario", list(SCENARIOS))
def test_known_scenario_is_honoured(control_file, scenario):
    control_file.write_text(json.dumps({"scenario": scenario}))
    assert run._read_scenario("normal") == scenario
    assert dashboard_app._active_scenario() == scenario


@pytest.mark.parametrize("value", _REJECTED)
def test_unknown_scenario_falls_back_to_the_default(control_file, value):
    control_file.write_text(json.dumps({"scenario": value}))
    assert run._read_scenario("storm") == "storm"
    assert dashboard_app._active_scenario() == "normal"


def test_missing_scenario_key_falls_back_to_the_default(control_file):
    control_file.write_text(json.dumps({"something_else": "flood"}))
    assert run._read_scenario("heatwave") == "heatwave"
    assert dashboard_app._active_scenario() == "normal"


def test_missing_control_file_uses_the_default(control_file):
    assert not control_file.exists()
    assert run._read_scenario("heatwave") == "heatwave"
    assert dashboard_app._active_scenario() == "normal"


@pytest.mark.parametrize("raw", [
    pytest.param(b"{not json at all", id="no-json"),
    pytest.param(b"", id="empty"),
    pytest.param(bytes(512), id="zeros"),             # what a power cut leaves behind
    pytest.param(b'{"scenario": "\xff\xfe', id="no-text")])
def test_malformed_control_file_uses_the_default(control_file, raw):
    control_file.write_bytes(raw)
    assert run._read_scenario("smog") == "smog"
    assert dashboard_app._active_scenario() == "normal"


def test_no_file_on_the_disk_stops_a_reader(control_file, monkeypatch):
    """Every reader of a local JSON file: no text at all, and lists in lists without an end."""
    monkeypatch.setattr(vernier_adapter, "CONFIG_PATH", control_file)
    for raw in (b"\xff\xfe", b"[" * 200_000):
        control_file.write_bytes(raw)
        assert run._read_scenario("smog") == "smog"
        assert dashboard_app._active_scenario() == "normal"
        assert vernier_adapter._configured_node("SOHO") == "SOHO"
        assert leaf_adapter.load_config(control_file)[0] is None
        assert leaf_panel.read_status(control_file) is None


@pytest.mark.parametrize("raw", _NON_OBJECT_JSON)
def test_non_object_control_file_uses_the_default(control_file, raw):
    # Valid JSON, but not the {"scenario": ...} object the writers produce.
    # Looking up a key on it used to raise AttributeError straight out of the
    # reader; it must fall back exactly like a malformed file instead. The bare
    # string case matters most: naming a real scenario at the top level still
    # does not satisfy the contract.
    control_file.write_text(raw)
    assert run._read_scenario("smog") == "smog"
    assert dashboard_app._active_scenario() == "normal"


@pytest.mark.parametrize("value", _REJECTED)
def test_readers_always_return_a_str(control_file, value):
    # Both signatures promise str; a wrong-typed value in the file must not
    # escape as one.
    control_file.write_text(json.dumps({"scenario": value}))
    assert isinstance(run._read_scenario("normal"), str)
    assert isinstance(dashboard_app._active_scenario(), str)


def test_written_scenario_round_trips(control_file):
    # Whatever the writers put in the file must still be readable back, so the
    # guard cannot break the dashboard's own scenario picker.
    for scenario in SCENARIOS:
        run._write_scenario(scenario)
        assert run._read_scenario("normal") == scenario
        dashboard_app._write_scenario(scenario)
        assert dashboard_app._active_scenario() == scenario
