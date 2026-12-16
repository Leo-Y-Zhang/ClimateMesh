"""Round 3: smog on the UK DAQI, and escalation bounded to one band.

Supporting terms (20 % of the other sub-scores), the AI multiplier and the
mesh multiplier together may lift a node at most ONE band above the band its
driving hazard sub-score reaches on its own: a SAFE hazard can reach at most
MODERATE (no alert), a MODERATE hazard at most WARNING, a WARNING hazard
CRITICAL. Each test builds the reading by hand, so the numbers are checkable
on paper.
"""
from __future__ import annotations

import random

import pytest

from backend.risk_engine import (CRITICAL, MODERATE, SAFE, WARNING, _aqi_sub,
                                 _contributor_phrase, calculate_base, compute_all,
                                 risk_level)
from config.nodes import NODES_BY_ID
from sensors.base import make_reading

ORDER = [SAFE, MODERATE, WARNING, CRITICAL]


class MaximumAnomaly:
    """The AI at its design ceiling (x1.5) on every reading."""

    def predict_many(self, rows):
        return [{"score": 1.0, "is_anomaly": True} for _ in rows]


class NoAnomaly:
    def predict_many(self, rows):
        return [{"score": 0.0, "is_anomaly": False} for _ in rows]


def _mesh(**values):
    """All 20 nodes reporting the same values, so every node is corroborated."""
    base = dict(temperature=15.0, humidity=60.0, air_quality=2, water_level=0.3,
                wind_speed=4.0, wind_chill=15.0, heat_index=15.0,
                barometric_pressure=1013.0)
    base.update(values)
    return [make_reading(node, source="simulation", **base) for node in NODES_BY_ID.values()]


def _node(results, node_id="CENTRAL-LDN"):
    return next(r for r in results if r["node_id"] == node_id)


@pytest.mark.parametrize("index,expected_sub,band", [
    (1, 0.0, SAFE), (2, 0.0, SAFE), (3, 0.0, SAFE),
    (4, 30.0, MODERATE), (5, 40.0, MODERATE), (6, 50.0, MODERATE),
    (7, 60.0, WARNING), (8, 66.7, WARNING), (9, 73.3, WARNING),
    (10, 80.0, CRITICAL),
])
def test_defra_bands_line_up_with_climate_mesh_bands(index, expected_sub, band):
    sub = round(_aqi_sub(index), 1)
    assert sub == expected_sub
    assert risk_level(sub) == band


def test_smog_contributor_uses_defras_band_words():
    assert _contributor_phrase("air quality", {"air_quality": 8}) == (
        "High air pollution (air quality index 8 of 10)")
    assert _contributor_phrase("air quality", {"air_quality": 10}) == (
        "Very High air pollution (air quality index 10 of 10)")
    assert _contributor_phrase("air quality", {"air_quality": 5}) == (
        "Moderate air pollution (air quality index 5 of 10)")


def test_ordinary_london_air_feeds_nothing():
    """DAQI 1-3 (Low) is no smog and adds no supporting term to other hazards."""
    for index in (1, 2, 3):
        result = _node(compute_all(_mesh(air_quality=index), MaximumAnomaly()))
        assert result["aqi_sub"] == 0.0
        assert result["score"] == 0.0 and result["level"] == SAFE


def test_a_safe_hazard_reaches_at_most_moderate():
    # water 1.9 m: water_sub 26.25 (SAFE). Supporting humidity 70 and pressure
    # 100 lift the base to 60.25; AI x1.5 and mesh x1.2 would give 100.
    result = _node(compute_all(_mesh(water_level=1.9, humidity=100.0,
                                     barometric_pressure=960.0), MaximumAnomaly()))
    assert result["hazard_level"] == SAFE and result["hazard_score"] == 26.2
    assert result["corroboration"] == "corroborated" and result["ai_multiplier"] == 1.5
    assert result["escalation_capped"] is True
    assert result["score"] == 59.9 and result["level"] == MODERATE
    assert "Capped at MODERATE" in result["explanation"]
    assert "at most one band above" in result["explanation"]


def test_a_moderate_hazard_reaches_at_most_warning():
    """The report's BRIXTON example: 0.1 C is a MODERATE cold hazard (49.2)."""
    result = _node(compute_all(_mesh(temperature=0.1, wind_chill=0.1, heat_index=0.1,
                                     humidity=97.0, air_quality=4), MaximumAnomaly()))
    assert result["hazard_level"] == MODERATE and result["temp_sub"] == 49.2
    assert result["dominant_hazard"] == "cold"
    assert result["escalation_capped"] is True
    assert result["score"] == 79.9 and result["level"] == WARNING
    assert "Capped at WARNING" in result["explanation"]


def test_a_warning_hazard_may_still_reach_critical():
    # water 3.4 m: water_sub 63 (WARNING); with mesh x1.2 it becomes CRITICAL.
    result = _node(compute_all(_mesh(water_level=3.4, humidity=90.0), NoAnomaly()))
    assert result["hazard_level"] == WARNING
    assert result["level"] == CRITICAL and result["score"] > 80
    assert result["escalation_capped"] is False
    assert "Capped" not in result["explanation"]


def test_high_daqi_alone_is_a_warning_and_very_high_is_critical():
    high = _node(compute_all(_mesh(air_quality=7), NoAnomaly()))
    assert high["dominant_hazard"] == "smog" and high["level"] in (WARNING, CRITICAL)
    assert "High air pollution (air quality index 7 of 10)" in high["explanation"]
    # The band is explained in the UK government's own health-advice words.
    assert ("UK health advice for high air pollution: Try to reduce your exposure to air "
            "pollution, especially if you’re experiencing symptoms.") in high["explanation"]
    assert "UK health advice" not in _node(compute_all(_mesh(water_level=3.4), NoAnomaly()))[
        "explanation"]
    very_high = _node(compute_all(_mesh(air_quality=10), NoAnomaly()))
    assert very_high["level"] == CRITICAL


def test_moderate_daqi_alerts_only_with_support_and_never_reaches_critical():
    moderate = _node(compute_all(_mesh(air_quality=6, humidity=100.0, barometric_pressure=960.0),
                                 MaximumAnomaly()))
    assert moderate["hazard_level"] == MODERATE and moderate["dominant_hazard"] == "smog"
    assert moderate["level"] == WARNING and moderate["escalation_capped"] is True


def test_the_cap_holds_for_any_inputs_and_only_ever_lowers():
    rng = random.Random(20261215)
    tops = {SAFE: 29.9, MODERATE: 59.9, WARNING: 79.9, CRITICAL: 100.0}
    capped_seen = 0
    for trial in range(300):
        detector = (MaximumAnomaly(), NoAnomaly())[trial % 2]
        values = dict(temperature=rng.uniform(-12, 46), humidity=rng.uniform(5, 100),
                      air_quality=rng.randint(1, 10), water_level=rng.uniform(0, 9),
                      wind_speed=rng.uniform(0, 36), barometric_pressure=rng.uniform(955, 1040))
        readings = []
        for node in NODES_BY_ID.values():
            jitter = {k: (v + rng.uniform(-0.5, 0.5) if k != "air_quality" else v)
                      for k, v in values.items()}
            readings.append(make_reading(node, source="simulation", wind_chill=jitter["temperature"],
                                         heat_index=jitter["temperature"], **jitter))
        by_id = {r["node_id"]: r for r in readings}
        for result in compute_all(readings, detector):
            hazard = ORDER.index(result["hazard_level"])
            assert ORDER.index(result["level"]) <= hazard + 1, result
            verdict = detector.predict_many([by_id[result["node_id"]]])[0]
            base = calculate_base(by_id[result["node_id"]], detector, verdict)
            uncapped = round(min(100.0, base["base_score"] * base["ai_multiplier"]
                                 * result["mesh_multiplier"]), 1)
            if result["escalation_capped"]:
                capped_seen += 1
                ceiling = ORDER[hazard + 1]
                assert result["score"] == tops[ceiling] < uncapped
                assert result["level"] == ceiling
                assert f"Capped at {ceiling}" in result["explanation"]
            else:
                assert result["score"] == uncapped
    assert capped_seen > 0   # the sweep really exercises the cap
