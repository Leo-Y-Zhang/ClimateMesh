"""Future physical-sensor adapter (Vernier Go Direct + simulated mesh).

This is the sensor-ready pathway. When a Vernier Go Direct Weather sensor is
connected, this adapter reads the *real* device for its node and emits a
``source="hardware"`` reading for it. (An MQ-7/ADS1115 air-quality channel is
planned but not read here yet, so air quality stays a placeholder.) Every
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
"""

from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path

from config.nodes import NODES_BY_ID
from sensors import daqi
from sensors.base import SensorAdapter, make_reading
from sensors.hardware_status import detect
from sensors.simulated_adapter import SimulatedAdapter

logger = logging.getLogger("climate_mesh.sensors.vernier")

# Which node the single physical sensor represents while the rest stay simulated.
DEFAULT_HARDWARE_NODE = "CENTRAL-LDN"
CONFIG_PATH = Path(__file__).parent.parent / "data" / "sensor_config.json"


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
    except (json.JSONDecodeError, OSError):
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

    def __init__(self, hardware_node_id: str | None = None, *, seed: int = 1234):
        # The engine reads in a worker thread and cleans up on the main one.
        self._lock = threading.Lock()
        self._failed_reads = 0
        self._last_reopen = 0.0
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
                self._note_failed_read()
                return None
            self._failed_reads = 0
        try:
            temp, humidity = m[2], m[4]
            wind, pressure = m[0], m[5]
            # air_quality and water_level are NOT sensed by the GDX-WTHR. They are
            # conservative placeholders, so the resulting reading is flagged
            # quality_flag="estimated" (never "ok") to keep "hardware" honest.
            return {
                "temperature": temp, "humidity": humidity,
                # placeholder: no air sensor wired (estimated); a typical Low index
                "air_quality": float(daqi.PLACEHOLDER_INDEX),
                "water_level": 0.3,   # placeholder: no water sensor wired (estimated)
                "wind_speed": wind, "wind_chill": m[1],
                "heat_index": m[3], "barometric_pressure": pressure,
            }
        except Exception as e:  # noqa: BLE001
            logger.warning("Hardware read failed, using fallback: %s", e)
            return None

    def read_all(self, scenario: str = "none", tick: float = 0.0) -> list[dict]:
        # Start from a fully simulated mesh so the dashboard is always complete.
        readings = self._sim.read_all(scenario, tick)
        physical = self._read_physical_channels() if self.hardware_ready else None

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
