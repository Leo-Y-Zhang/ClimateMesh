"""The three-minute judging demo (docs/leaf_node_demo.md), through the real engine.

Bench mode, with the leaf standing in for Regent's Canal (a river node with
four neighbours within 6 km) and the demo's bench flood depth of 5 cm. Each step is one
engine cycle exactly as run.py runs it: read, store in SQLite, compute_all,
maybe_alert. The demo script's claims are these assertions.
"""

from __future__ import annotations

import json

import pytest

from backend.risk_engine import alert_type_for, compute_all, maybe_alert
from data.database import get_alerts, get_latest_readings_per_node, insert_readings
from sensors.leaf_adapter import LeafConfig, LeafNodeAdapter
from sensors.simulated_adapter import SimulatedAdapter
from tests.leaf_fakes import leaf_payload

NODE = "REGENTS-CANAL"


class WaterUnderTheLeaf:
    """Each poll is a new measurement of whatever depth the demo has set."""

    def __init__(self):
        self.depth = 0.0
        self.seq = 0

    def __call__(self):
        self.seq += 1
        return json.dumps(leaf_payload(depth=self.depth, seq=self.seq)).encode()


@pytest.fixture
def demo(tmp_path, detector):
    water = WaterUnderTheLeaf()
    adapter = LeafNodeAdapter(LeafConfig("192.168.1.50", NODE, dry_depth_cm=0.5,
                                         flood_depth_cm=5.0),
                              SimulatedAdapter(demo=True), fetch_body=water,
                              status_path=tmp_path / "leaf_status.json",
                              today=lambda: "2026-12-15")

    def cycle(scenario):
        for _ in range(2):                    # a change counts from the second reading on,
            adapter.read_all(scenario, 0.0)   # and a level falls on the third in a row
        insert_readings(adapter.read_all(scenario, 0.0))
        latest = get_latest_readings_per_node()
        risk = {r["node_id"]: r for r in compute_all(latest, detector)}[NODE]
        reading = next(r for r in latest if r["node_id"] == NODE)
        assert reading["source"] == "hardware"
        return risk, maybe_alert(reading, risk)

    return water, cycle


def test_the_three_minute_demo(demo):
    water, cycle = demo

    # Before: the leaf is dry and every node is normal.
    risk, raised = cycle("normal")
    assert risk["level"] == "SAFE" and not raised

    # Step 1: water under the lone leaf. No neighbour agrees, so the engine
    # damps it and calls it a possible sensor fault, not a flood.
    water.depth = 6.0
    risk, raised = cycle("normal")
    assert risk["corroboration"] == "uncorroborated" and risk["mesh_multiplier"] == 0.75
    assert risk["level"] == "WARNING"
    assert risk["explanation"].startswith("Check the sensor at Regent's Canal")
    assert "none of its 4 neighbours" in risk["explanation"]
    assert alert_type_for(risk) == "sensor-check" and raised
    alert = get_alerts(limit=1)[0]
    assert (alert["alert_type"], alert["severity"], alert["source"]) == (
        "sensor-check", "warning", "hardware")

    # Step 2: the neighbours switched to the flood scenario. Three of the four
    # now agree, so the same water is corroborated: CRITICAL, flood playbook.
    risk, raised = cycle("flood")
    assert risk["corroboration"] == "corroborated" and risk["correlated_count"] == 3
    assert risk["level"] == "CRITICAL" and risk["score"] == 100.0
    assert alert_type_for(risk) == "flood" and raised
    alert = get_alerts(limit=1)[0]
    assert (alert["alert_type"], alert["severity"]) == ("flood", "critical")
    assert "drains" in alert["playbook"]

    # Step 3: dry the leaf. Its node returns to SAFE at once, even while the
    # neighbours are still in the flood scenario: the leaf's own reading
    # drives its node.
    water.depth = 0.0
    risk, raised = cycle("flood")
    assert risk["level"] == "SAFE" and risk["score"] == 0.0 and not raised
    risk, raised = cycle("normal")
    assert risk["level"] == "SAFE" and not raised


# The table in docs/leaf_node_demo.md, "What happens exactly". The water
# score on its own sets the ceiling of round 3's bounded escalation (one band
# above it); no row of the demo reaches that ceiling, so none is capped.
@pytest.mark.parametrize("depth, scenario, level, score, water_alone", [
    (0.0, "normal", "SAFE", 0, "SAFE"),
    (4.0, "normal", "MODERATE", 52, "WARNING"),    # rising but unconfirmed: no alert yet
    (6.0, "normal", "WARNING", 66, "CRITICAL"),    # past the flood depth, alone: a sensor check
    (7.0, "normal", "WARNING", 71, "CRITICAL"),
    (6.0, "flood", "CRITICAL", 100, "CRITICAL"),   # three neighbours agree
    (0.0, "flood", "SAFE", 0, "SAFE"),             # dry leaf, flooded neighbours
])
def test_the_demo_table(demo, depth, scenario, level, score, water_alone):
    water, cycle = demo
    water.depth = depth
    risk, _ = cycle(scenario)
    assert risk["level"] == level
    assert risk["score"] == pytest.approx(score, abs=3)
    assert risk["hazard_level"] == water_alone
    assert risk["escalation_capped"] is False
