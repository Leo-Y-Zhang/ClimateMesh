"""Sensor adapter factory.

Maps an operating mode to a concrete adapter. All fallback decisions live here
so the launcher, smoke test, and dashboard agree on behaviour. Every path
returns an adapter plus a list of human-readable notes describing exactly what
happened (e.g. "API unreachable — fell back to simulation"), which the launcher
prints and the dashboard surfaces.
"""

from __future__ import annotations

from sensors.base import SensorAdapter
from sensors.hardware_status import detect, has_hardware
from sensors.simulated_adapter import SimulatedAdapter


def create_adapter(mode: str, *, demo: bool = False, seed: int = 1234) -> tuple[SensorAdapter, list[str]]:
    """Return ``(adapter, notes)`` for the requested mode.

    Modes: simulation, demo, api, hardware, leaf, leaf-bench, auto. ``demo``/judge
    use a deterministic simulated adapter. ``api`` and ``hardware`` fall back to
    simulation (with a recorded note) when their backing source is unavailable,
    so the system always runs. ``leaf`` and ``leaf-bench`` add the Pico 2 W leaf
    node from data/sensor_config.json (see sensors/leaf_adapter.py), as ``auto``
    also does when one is configured.
    """
    notes: list[str] = []
    mode = (mode or "simulation").lower()

    if mode == "simulation":
        if demo:  # --judge-mode: the seeded generator, so frames are screenshot-stable
            return SimulatedAdapter(demo=True, seed=seed), [
                "Deterministic offline data (judge mode) — no internet or sensors required."]
        return SimulatedAdapter(demo=False, seed=seed), ["Offline simulation — no internet or sensors required."]

    if mode == "demo":
        return SimulatedAdapter(demo=True, seed=seed), ["Deterministic demo data — stable for screenshots and video."]

    if mode == "api":
        return _make_api(seed)

    if mode in ("leaf", "leaf-bench"):
        # The Pico 2 W leaf node over the live API mesh (falling back to the
        # simulation), or, on the bench, over the digital twin so a demo can
        # put the other nodes into a scenario while the leaf stays real.
        if mode == "leaf-bench":
            base, notes = SimulatedAdapter(demo=True, seed=seed), [
                "Bench: every other node is the digital twin and follows the scenario picker."]
        else:
            base, notes = _make_api(seed)
        return _with_leaf(base, notes, seed, asked=True)

    if mode == "hardware":
        from sensors.vernier_adapter import VernierAdapter
        adapter = VernierAdapter(seed=seed)
        if adapter.hardware_ready:
            notes.append("Physical Vernier sensor active — hardware node live over simulated mesh.")
        else:
            notes.append("No physical sensor available — fallback simulation active (system still runs).")
        return adapter, notes

    if mode == "auto":
        if has_hardware():
            # has_hardware() is library-level; the device may still not open,
            # so build the adapter and report its *effective* readiness.
            from sensors.vernier_adapter import VernierAdapter
            adapter = VernierAdapter(seed=seed)
            if adapter.hardware_ready:
                notes.append("Auto: physical Vernier sensor active — hardware node over simulated mesh.")
                return _with_leaf(adapter, notes, seed)
            # Driver installed but no device answered: keep walking the
            # documented chain (hardware -> API -> simulation).
            adapter.cleanup()
            notes.append("Auto: Vernier driver present but no device opened — trying live API.")
        adapter, n = _make_api(seed)
        if adapter.source == "api":
            notes.append("Auto: no sensors — live API mode selected.")
        else:
            notes.append("Auto: no sensors and API unreachable — simulation selected.")
        notes.extend(n)
        return _with_leaf(adapter, notes, seed)

    return SimulatedAdapter(demo=False, seed=seed), [f"Unknown mode {mode!r} — defaulted to simulation."]


def _with_leaf(base: SensorAdapter, notes: list[str], seed: int,
               asked: bool = False) -> tuple[SensorAdapter, list[str]]:
    """Put the configured Pico 2 W leaf node over ``base``; with none, return ``base``.

    A configured leaf that is not answering yet is still polled, so it joins
    the run as soon as it does; until then its node uses ``base``, flagged
    "missing". Only a leaf that answered makes the run's source "hardware".
    """
    from sensors.leaf_adapter import LeafNodeAdapter, load_config
    config, reason = load_config()
    if config is None:
        if asked:
            notes.append(f"No leaf node configured ({reason}); see docs/leaf_node.md. "
                         "Running without it.")
        return base, notes
    adapter = LeafNodeAdapter(config, base, seed=seed)
    prefix = "" if asked else "Auto: "
    where = f"leaf node at {config.address} ({config.node_id})"
    if adapter.probe():
        notes.append(f"{prefix}Physical {where} answered: that node uses its measured water level.")
    else:
        why = (f"is not answering yet ({adapter.last_error})" if adapter.last_error else
               "answers, but has not just measured a water depth")
        notes.append(f"{prefix}The {where} {why}; that "
                     "node uses its normal source, flagged missing, until it does.")
    return adapter, notes


def _make_api(seed: int) -> tuple[SensorAdapter, list[str]]:
    """Build the API adapter, probing connectivity once; fall back if offline."""
    from sensors.api_adapter import ApiAdapter, ApiUnavailable
    adapter = ApiAdapter()
    try:
        adapter.read_all()  # connectivity probe
        return adapter, ["Live Open-Meteo API data across 20 real London locations."]
    except ApiUnavailable as e:
        return (SimulatedAdapter(demo=False, seed=seed),
                [f"API unreachable ({e}) — fell back to offline simulation."])


__all__ = ["create_adapter", "detect", "SimulatedAdapter", "SensorAdapter"]
