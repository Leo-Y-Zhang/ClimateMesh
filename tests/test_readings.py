"""Tests for the canonical reading shape and the simulated adapter."""

from __future__ import annotations

import pytest

from config.nodes import NODES
from sensors.base import (
    MEASUREMENT_FIELDS, make_reading, validate_reading, VALID_SOURCES,
)
from sensors.simulated_adapter import SimulatedAdapter
from simulation.scenarios import SCENARIOS


def test_simulated_adapter_produces_20_nodes():
    readings = SimulatedAdapter(demo=True).read_all("normal", tick=0.0)
    assert len(readings) == 20
    assert {r["node_id"] for r in readings} == {n["node_id"] for n in NODES}


def test_every_reading_matches_canonical_shape():
    readings = SimulatedAdapter(demo=True).read_all("flood", tick=1.0)
    for r in readings:
        validate_reading(r)  # raises if malformed
        for field in MEASUREMENT_FIELDS:
            assert isinstance(r[field], (int, float))


def test_simulated_source_is_labelled_and_flagged():
    sim = SimulatedAdapter(demo=False).read_all("normal", tick=0.0)
    assert all(r["source"] == "simulation" for r in sim)
    assert all(r["is_simulated"] is True for r in sim)

    demo = SimulatedAdapter(demo=True).read_all("normal", tick=0.0)
    assert all(r["source"] == "demo" for r in demo)
    assert all(r["is_simulated"] is True for r in demo)


def test_demo_mode_is_deterministic():
    a = SimulatedAdapter(demo=True).read_all("flood", tick=0.0)
    b = SimulatedAdapter(demo=True).read_all("flood", tick=0.0)
    assert [r["temperature"] for r in a] == [r["temperature"] for r in b]


def test_make_reading_rejects_bad_source():
    node = NODES[0]
    with pytest.raises(ValueError):
        make_reading(node, temperature=15, humidity=60, air_quality=2,
                     water_level=0.3, wind_speed=4, wind_chill=15, heat_index=15,
                     barometric_pressure=1013, source="not_a_source")


def test_air_quality_is_the_uk_daily_air_quality_index():
    """One official scale end to end: a whole DAQI value from 1 to 10."""
    node = NODES[0]
    other = dict(temperature=15, humidity=60, water_level=0.3, wind_speed=4,
                 wind_chill=15, heat_index=15, barometric_pressure=1013, source="simulation")
    assert make_reading(node, air_quality=3.49, **other)["air_quality"] == 3.0
    assert make_reading(node, air_quality=6.5, **other)["air_quality"] == 7.0  # half up
    # The retired 0-500 scale (and anything off the 1-10 index) fails loudly
    # rather than being clipped into a plausible-looking index.
    for off_scale in (0.4, 10.5, 40, 320):
        with pytest.raises(ValueError, match="air quality index"):
            make_reading(node, air_quality=off_scale, **other)
    for scenario in SCENARIOS:
        for reading in SimulatedAdapter(demo=True).read_all(scenario, tick=0.0):
            validate_reading(reading)
            assert reading["air_quality"] in range(1, 11)
    bad = SimulatedAdapter(demo=True).read_all("normal", tick=0.0)[0]
    bad["air_quality"] = 55.0
    with pytest.raises(ValueError, match="air quality index"):
        validate_reading(bad)


def test_all_scenarios_generate_full_mesh():
    for scenario in SCENARIOS:
        readings = SimulatedAdapter(demo=True).read_all(scenario, tick=0.0)
        assert len(readings) == 20, scenario


def test_valid_sources_constant():
    assert set(VALID_SOURCES) == {"simulation", "demo", "api", "hardware", "archive"}
