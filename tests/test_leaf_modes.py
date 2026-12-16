"""The leaf node in run.py's modes: leaf, leaf-bench and auto.

No network: the live-API step is replaced by its offline fallback, and the
leaf is the stand-in Pico on 127.0.0.1 (or nothing at all).
"""

from __future__ import annotations

import json

import pytest

import run
import sensors
from data.database import get_latest_readings_per_node, get_latest_run_meta
from sensors import create_adapter, leaf_adapter
from sensors.leaf_adapter import LeafNodeAdapter
from sensors.simulated_adapter import SimulatedAdapter
from tests.leaf_fakes import StandInLeaf, answer_json, leaf_payload

NODE = "REGENTS-CANAL"


@pytest.fixture
def leaf_settings(tmp_path, monkeypatch):
    """Point the leaf settings and status file at temporary files; returns a writer."""
    path = tmp_path / "sensor_config.json"
    monkeypatch.setattr(leaf_adapter, "CONFIG_PATH", path)
    monkeypatch.setattr(leaf_adapter, "STATUS_PATH", tmp_path / "leaf_status.json")

    def write(address):
        path.write_text(json.dumps({"leaf_node": {
            "address": address, "node_id": NODE, "dry_depth_cm": 0.5, "flood_depth_cm": 10.0,
            "timeout_seconds": 0.5}}))
    return write


@pytest.fixture
def offline(monkeypatch):
    """The live-API step, as it behaves with no internet."""
    monkeypatch.setattr(sensors, "has_hardware", lambda: False)
    monkeypatch.setattr(sensors, "_make_api", lambda seed: (
        SimulatedAdapter(demo=False, seed=seed),
        ["API unreachable (test) — fell back to offline simulation."]))


@pytest.fixture
def pico():
    leaf = StandInLeaf()
    leaf.behaviours.append(lambda conn: answer_json(
        leaf_payload(depth=6.0, seq=len(leaf.requests), day=leaf_adapter.london_today()))(conn))
    yield leaf
    leaf.close()


def _leaf(readings):
    return next(r for r in readings if r["node_id"] == NODE)


def test_the_leaf_modes_are_offered():
    assert run.build_parser().parse_args(["--mode", "leaf"]).mode == "leaf"
    assert run.build_parser().parse_args(["--mode", "leaf-bench"]).mode == "leaf-bench"


def test_leaf_mode_without_a_leaf_runs_the_normal_mesh_and_says_why(leaf_settings, offline):
    leaf_settings("")
    adapter, notes = create_adapter("leaf")
    assert not isinstance(adapter, LeafNodeAdapter)
    assert adapter.source == "simulation"
    assert any("No leaf node configured" in n for n in notes)


def test_leaf_mode_with_an_answering_leaf(leaf_settings, offline, pico):
    leaf_settings(pico.address)
    adapter, notes = create_adapter("leaf")
    assert isinstance(adapter, LeafNodeAdapter)
    assert adapter.source == "hardware"
    assert any(pico.address in n and "answered" in n for n in notes)
    readings = adapter.read_all("normal", 0.0)
    assert _leaf(readings)["source"] == "hardware"
    assert {r["source"] for r in readings if r["node_id"] != NODE} == {"simulation"}
    adapter.cleanup()


def test_leaf_mode_keeps_polling_a_leaf_that_is_not_answering_yet(leaf_settings, offline):
    leaf_settings("127.0.0.1:9")                     # the discard port: nothing answers
    adapter, notes = create_adapter("leaf")
    assert isinstance(adapter, LeafNodeAdapter)
    assert adapter.source == "simulation"
    assert any("not answering yet" in n for n in notes)
    assert _leaf(adapter.read_all("normal", 0.0))["quality_flag"] == "missing"


def test_bench_mode_puts_the_leaf_over_the_demo_mesh(leaf_settings, pico):
    leaf_settings(pico.address)
    adapter, notes = create_adapter("leaf-bench")
    readings = adapter.read_all("flood", 0.0)
    assert _leaf(readings)["source"] == "hardware"
    assert {r["source"] for r in readings if r["node_id"] != NODE} == {"demo"}
    assert any("scenario" in n for n in notes)


def test_auto_mode_adds_a_configured_leaf(leaf_settings, offline, pico):
    leaf_settings(pico.address)
    adapter, notes = create_adapter("auto")
    assert isinstance(adapter, LeafNodeAdapter) and adapter.source == "hardware"
    assert any(n.startswith("Auto:") for n in notes)


def test_auto_mode_without_a_leaf_is_unchanged(leaf_settings, offline):
    leaf_settings("")
    adapter, notes = create_adapter("auto")
    assert isinstance(adapter, SimulatedAdapter)
    assert not any("leaf" in n.lower() for n in notes)


def test_the_engine_polls_a_leaf_every_two_seconds_even_over_the_live_api():
    class Api:
        source = "api"

    leaf = LeafNodeAdapter(leaf_adapter.LeafConfig("127.0.0.1:9", NODE), Api())
    assert run.loop_interval(leaf, "api") == 2.0
    assert run.loop_interval(Api(), "api") == 60.0
    assert run.loop_interval(SimulatedAdapter(), "simulation") == 2.0


def test_one_bench_cycle_stores_the_leaf_as_hardware(leaf_settings, pico, tmp_path, monkeypatch):
    monkeypatch.setattr(run, "DEMO_CONTROL_PATH", tmp_path / "demo_control.json")
    leaf_settings(pico.address)
    assert run.main(["--mode", "leaf-bench", "--judge-mode", "--once"]) == 0
    stored = {r["node_id"]: r for r in get_latest_readings_per_node()}
    assert stored[NODE]["source"] == "hardware" and stored[NODE]["is_simulated"] == 0
    assert stored["CAMDEN"]["source"] == "demo"
    assert get_latest_run_meta()["source"] == "hardware"
