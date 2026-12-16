"""Canonical readings from recorded hourly arrays; no network or scenario deltas.

Air quality is the UK Daily Air Quality Index, computed from the fixture's
hourly pollutant concentrations (``fixture["pollutants"]``), whose lead-in
hours complete the 24-hour and 8-hour means before the first replayed hour.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from config.nodes import NODES
from simulation.replay_io import read_json
from sensors import daqi
from sensors.api_adapter import _water_level_proxy
from sensors.base import SensorAdapter, make_reading
from simulation.engine import _heat_index, _wind_chill


def daqi_by_node(fixture: dict) -> dict[str, list[int | None]]:
    """Each node's UK DAQI for every fixture hour (None where nothing is known)."""
    block = fixture.get("pollutants")
    if block is None:
        raise ValueError("fixture has no pollutant concentrations for the UK DAQI; "
                         "run scripts/fetch_history.py --add-pollutants")
    lead = block["lead_in_hours"]
    if block["hours"][lead:] != fixture["hours"]:
        raise ValueError("pollutant hours do not line up with the fixture hours")
    return {node_id: daqi.index_series(arrays)[lead:]
            for node_id, arrays in block["nodes"].items()}


def training_air(fixture: dict) -> dict:
    """The training window's pollutant concentrations, with their lead-in hours."""
    return fixture["training"]["pollutants"]


class HistoryAdapter(SensorAdapter):
    source = "archive"

    def __init__(self, fixture_path, rain_override=None):
        self.fixture = read_json(fixture_path)
        self.rain_override = rain_override or {}
        for node_id, values in self.rain_override.items():
            if node_id not in self.fixture["nodes"] or len(values) != len(self.fixture["hours"]):
                raise ValueError("rain override must match an existing node and all event hours")
        self.daqi = daqi_by_node(self.fixture)

    def read_hour(self, i: int) -> list[dict]:
        hours = self.fixture["hours"]
        hour = hours[i]
        timestamp = datetime.fromisoformat(hour).replace(
            tzinfo=ZoneInfo(self.fixture["timezone"])).astimezone(timezone.utc).isoformat()
        day_start = i
        while day_start > 0 and hours[day_start - 1][:10] == hour[:10]:
            day_start -= 1
        readings = []
        for node in NODES:
            data = self.fixture["nodes"][node["node_id"]]
            temp = data["temperature_2m"][i]
            humidity = data["relative_humidity_2m"][i]
            wind = data["wind_speed_10m"][i]
            apparent = data["apparent_temperature"][i]
            if apparent is None:
                wind_chill, heat_index = _wind_chill(temp, wind), _heat_index(temp, humidity)
            else:
                wind_chill = min(apparent, temp) if temp < 12 else temp
                heat_index = max(apparent, temp) if temp >= 26 else temp
            rain = self.rain_override.get(node["node_id"], data["precipitation"])
            total = math.fsum(rain[day_start:i + 1])  # exactly rounded on every Python version
            env = node["environment"]
            readings.append(make_reading(
                node, temperature=temp, humidity=humidity,
                wind_speed=wind, barometric_pressure=data["pressure_msl"][i],
                wind_chill=wind_chill, heat_index=heat_index,
                water_level=_water_level_proxy(env, total),
                air_quality=(self.daqi[node["node_id"]][i]
                             if self.daqi[node["node_id"]][i] is not None
                             else daqi.PLACEHOLDER_INDEX),
                source=self.source, quality_flag="estimated", scenario="none", timestamp=timestamp,
            ))
        return readings

    def read_all(self, scenario: str = "none", tick: float = 0.0) -> list[dict]:
        """A tick is an integer hour index, starting at zero."""
        if int(tick) != tick or tick < 0:
            raise ValueError("history tick must be a nonnegative integer hour index")
        return self.read_hour(int(tick))
