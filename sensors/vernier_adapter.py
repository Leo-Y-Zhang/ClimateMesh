"""Future physical-sensor adapter (Vernier Go Direct + simulated mesh).

This is the sensor-ready pathway. When a Vernier Go Direct Weather sensor is
connected, this adapter reads the *real* device for its node and emits a
``source="hardware"`` reading for it. (An air-quality channel is planned
but not read here yet, so air quality stays a placeholder.) Every
other node in the mesh keeps producing simulated data so the dashboard stays
full while a single physical node is validated against the digital twin.

Crucially: if no hardware is present, this adapter does **not** crash. It logs
a clear warning, marks the hardware node's reading ``quality_flag="missing"``
(falling back to simulated values), and the system keeps running. No physical
sensor data is ever fabricated — a fabricated value is labelled as simulated.

Source honesty (the judged invariant):
  * ``self.source`` is the *effective* provenance — ``"hardware"`` **only** when
    a real Vernier device is actually open and ready, otherwise ``"simulation"``.
    A driver library being importable is not enough; the device must open.
  * A genuine hardware read still carries two non-measured placeholder channels
    (air quality, water level) because the GDX-WTHR does not sense them, so the
    reading is flagged ``quality_flag="estimated"`` — ``"hardware"/"ok"`` never
    covers a fabricated channel.
  * A failed/absent read keeps the simulated values, stays ``source="simulation"``
    and is flagged ``quality_flag="missing"``.
  * A channel whose number is missing or impossible (None, NaN, 900 degrees) makes
    the read a failed one. It is never scored, because the engine reads "no
    number" as 0, which looks calm.
  * One exception to both: if what the sensor last measured puts its place above
    SAFE, and higher than the simulation does, those values are kept, still
    ``"hardware"`` but flagged ``"stale"``, until it measures again. A place never
    steps down because its sensor died in the heatwave or the gale.
"""

from __future__ import annotations

import json
import logging
import math
import threading
import time
from pathlib import Path

from config.nodes import NODES_BY_ID
from sensors import daqi
from sensors.base import SensorAdapter, make_reading
from sensors.hardware_status import detect
from sensors.simulated_adapter import SimulatedAdapter
from simulation.engine import _heat_index, _wind_chill

logger = logging.getLogger("climate_mesh.sensors.vernier")

# Which node the single physical sensor represents while the rest stay simulated.
DEFAULT_HARDWARE_NODE = "CENTRAL-LDN"
CONFIG_PATH = Path(__file__).parent.parent / "data" / "sensor_config.json"

# The measured channels: place in the device's answer, and the lowest and highest
# value London weather can give, with room for the sensor's own error.
_MEASURED = {
    "wind_speed": (0, -1.0, 90.0),
    "temperature": (2, -40.0, 60.0),
    "humidity": (4, 1.0, 105.0),
    "barometric_pressure": (5, 870.0, 1090.0),
}
# air_quality and water_level are NOT sensed by the GDX-WTHR. They are conservative
# placeholders (a typical Low index, a normal level), so a reading that holds them is
# flagged "estimated", never "ok", to keep "hardware" honest.
_PLACEHOLDERS = {"air_quality": float(daqi.PLACEHOLDER_INDEX), "water_level": 0.3}


def _number(value) -> float | None:
    """The value as a number, or None if there is none (None, NaN, infinity, text)."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _severity(reading: dict) -> float:
    """The engine's own score for a reading, before the AI and the mesh."""
    from backend.risk_engine import calculate_base     # here, so a sensor check loads no model
    return calculate_base(reading, None, {"score": 0.0, "is_anomaly": False})["base_score"]


def _configured_node(default: str) -> str:
    """Read the hardware node id from sensor_config.json if present.

    Only an object whose "hardware_node_id" names a node in the mesh is
    honoured. This runs inside ``VernierAdapter.__init__``, so any other shape
    has to fall back to the default rather than raise: an exception here takes
    down ``--mode hardware`` itself, not just the config lookup.
    """
    try:
        if CONFIG_PATH.exists():
            config = json.loads(CONFIG_PATH.read_text())
            if isinstance(config, dict):
                node = config.get("hardware_node_id")
                # NODES_BY_ID is a dict, so an unhashable value here would
                # raise TypeError out of the membership test, not simply miss.
                if isinstance(node, str) and node in NODES_BY_ID:
                    return node
    except (ValueError, OSError, RecursionError):
        pass
    return default


class VernierAdapter(SensorAdapter):
    """Reads one physical node (if hardware present) over a simulated mesh.

    ``source`` is set per-instance to the *effective* provenance so it can never
    overstate: it is ``"hardware"`` only once a real device has actually opened.
    """

    # Default before construction; __init__ sets the effective value.
    source = "simulation"

    #: Vernier's ``gdx`` helper reports a failed USB open by printing, not
    #: raising: it returns with its ``devices`` list empty. On the real Pi 5 that
    #: happened on some engine starts, so the open is checked and retried.
    OPEN_ATTEMPTS = 3
    OPEN_RETRY_DELAY = 1.0
    #: A device that stops answering mid-run (unplugged, USB reset) is reopened
    #: after this many failed reads in a row, at most once per interval.
    REOPEN_AFTER_FAILED_READS = 3
    REOPEN_MIN_INTERVAL = 30.0
    #: Somebody is asked to check a sensor that has not measured for this long.
    REPORT_AFTER_S = 60.0
    #: Up to this score a place is SAFE (backend/risk_engine.py).
    SAFE_BELOW = 30.0

    def __init__(self, hardware_node_id: str | None = None, *, seed: int = 1234):
        # The engine reads in a worker thread and cleans up on the main one.
        self._lock = threading.Lock()
        self._failed_reads = 0
        self._last_reopen = 0.0
        self._clock = time.monotonic
        self._known: dict[str, float] = {}      # the last good number of each measured channel
        self._bad_since: float | None = None    # when the reads stopped being complete
        self._problem = ""
        self._kept = False                      # the last values are standing in
        self.hardware_node_id = hardware_node_id or _configured_node(DEFAULT_HARDWARE_NODE)
        self.status = detect()
        # ``any_physical_sensor_detected`` only means the driver *library* is
        # importable; a real device may still be absent. We downgrade
        # ``hardware_ready`` to False inside ``_try_open_device`` if the open
        # fails, so ``hardware_ready`` ends up True only for a live device.
        self.hardware_ready = self.status["any_physical_sensor_detected"]
        # The rest of the mesh is always simulated in hardware mode.
        self._sim = SimulatedAdapter(demo=False, seed=seed)
        self._device = None
        if self.hardware_ready:
            self._device = self._try_open_device()
        if not self.hardware_ready:
            logger.warning(self.status["summary"])
        # Effective source: "hardware" ONLY when a real device is open and ready.
        self.source = "hardware" if self.hardware_ready else "simulation"

    def _try_open_device(self):
        """Attempt to open the real Vernier device. Returns None on any failure."""
        device = self._open_device()
        if device is None:
            self.hardware_ready = False
        return device

    def _open_device(self):
        """Open the device, retrying a failed open. Returns None if it never opens."""
        error: object = "no device registered"
        for attempt in range(1, self.OPEN_ATTEMPTS + 1):
            device = None
            try:  # Imported lazily so the module loads fine without the library.
                from gdx import gdx as gdx_module
                device = gdx_module.gdx()
                device.open(connection="usb")
                if getattr(device, "devices", None) == []:
                    raise OSError("gdx registered no device after open")
                device.select_sensors([1, 3, 4, 5, 7, 10])  # wind, chill, temp, heat idx, humidity, pressure
                device.start(2000)
                logger.info("Vernier GDX-WTHR opened on USB (attempt %d)", attempt)
                return device
            except Exception as e:  # noqa: BLE001 - hardware can fail in many ways
                error = e
                _close_quietly(device)
                if attempt < self.OPEN_ATTEMPTS:
                    time.sleep(self.OPEN_RETRY_DELAY)
        logger.error("Hardware open failed after %d attempts, falling back to simulation: %s",
                     self.OPEN_ATTEMPTS, error)
        return None

    def _note_failed_read(self) -> None:
        """Count a failed read; reopen the device after several in a row."""
        self._failed_reads += 1
        if self._failed_reads < self.REOPEN_AFTER_FAILED_READS:
            return
        now = time.monotonic()
        if now - self._last_reopen < self.REOPEN_MIN_INTERVAL:
            return
        self._last_reopen, self._failed_reads = now, 0
        logger.warning("Vernier device stopped answering; reopening it")
        _close_quietly(self._device)
        self._device = self._open_device()

    def _read_physical_channels(self) -> dict | None:
        """Read the real device. Returns channel dict, or None if read failed."""
        with self._lock:
            m = None
            if self._device:
                try:
                    m = self._device.read()
                except Exception as e:  # noqa: BLE001
                    logger.warning("Hardware read failed, using fallback: %s", e)
            if m is None or len(m) < 6:
                self._problem = "it has stopped answering"
                self._note_failed_read()
                return None
            self._failed_reads = 0
            now = {}
            for channel, (index, low, high) in _MEASURED.items():
                value = _number(m[index])
                if value is not None and low <= value <= high:
                    now[channel] = value
            self._known.update(now)
            absent = [c.replace("_", " ") for c in _MEASURED if c not in now]
            if absent:
                self._problem = f"it gives no usable number for {' and '.join(absent)}"
                return None
            return {**now, **_PLACEHOLDERS, **self._felt(now, _number(m[1]), _number(m[3]))}

    @staticmethod
    def _felt(now: dict, chill: float | None = None, heat: float | None = None) -> dict:
        """The two worked-out channels, worked out here if the device gives no number."""
        return {
            "wind_chill": (_wind_chill(now["temperature"], now["wind_speed"])
                           if chill is None else chill),
            "heat_index": (_heat_index(now["temperature"], now["humidity"])
                           if heat is None else heat),
        }

    def _last_known(self, simulated: dict) -> dict | None:
        """What the sensor last said, if that is above SAFE and above the simulation."""
        if not self._known:
            return None
        values = {c: simulated[c] for c in _MEASURED} | self._known | _PLACEHOLDERS
        kept = make_reading(NODES_BY_ID[self.hardware_node_id], source="hardware",
                            quality_flag="stale", scenario="observed",
                            **(values | self._felt(values)))
        return kept if _severity(kept) >= max(self.SAFE_BELOW, _severity(simulated)) else None

    def sensor_problems(self) -> list[tuple[str, str]]:
        """(node id, message) if somebody has to look at the sensor, in plain words."""
        if self._bad_since is None or self._clock() - self._bad_since <= self.REPORT_AFTER_S:
            return []
        name = NODES_BY_ID[self.hardware_node_id]["node_name"]
        now = ("This place stays at a high level until the sensor can measure again"
               if self._kept else "We do not know what the weather is there now")
        return [(self.hardware_node_id, f"Check the sensor at {name}: {self._problem}. {now}.")]

    def read_all(self, scenario: str = "none", tick: float = 0.0) -> list[dict]:
        # Start from a fully simulated mesh so the dashboard is always complete.
        readings = self._sim.read_all(scenario, tick)
        physical = self._read_physical_channels() if self.hardware_ready else None
        self._kept = False
        if physical is not None:
            self._bad_since = None
        elif self.hardware_ready and self._bad_since is None:
            self._bad_since = self._clock()

        for r in readings:
            if r["node_id"] != self.hardware_node_id:
                continue
            node = NODES_BY_ID[self.hardware_node_id]
            if physical is not None:
                # Genuine hardware read of temp/humidity/wind/pressure. Two
                # channels (air quality, water level) are non-measured
                # placeholders, so the reading is flagged "estimated" — a
                # "hardware"/"ok" label must never cover a fabricated channel.
                # The physical values are LIVE and UNMODIFIED: scenario deltas
                # are only applied to simulated nodes (simulation/engine.py), so
                # this real reading is stamped "observed", never the scenario
                # name (which would falsely imply a delta was applied to it).
                readings[readings.index(r)] = make_reading(
                    node, source="hardware", quality_flag="estimated",
                    scenario="observed", **physical,
                )
            elif (kept := self._last_known(r)) is not None:
                self._kept = True
                readings[readings.index(r)] = kept
            else:
                # No hardware: keep simulated values but flag the gap clearly.
                r["quality_flag"] = "missing"
            break
        return readings

    def cleanup(self) -> None:
        # Wait briefly for a read in flight: gdx is not safe to close under it.
        locked = self._lock.acquire(timeout=5)
        try:
            device, self._device = self._device, None
            if device is not None:
                try:
                    device.stop()
                except Exception:  # noqa: BLE001
                    pass
                _close_quietly(device)
        finally:
            if locked:
                self._lock.release()
        self._sim.cleanup()


def _close_quietly(device) -> None:
    if device is None:
        return
    try:
        device.close()
    except Exception:  # noqa: BLE001
        pass
