"""Climate Mesh launcher.

Starts the data source (per mode) and the risk engine. The dashboard runs
separately and reads the same SQLite database.

Operating modes
---------------
    simulation   Offline realistic generated data (default; no internet/sensors)
    demo         Deterministic, polished, screenshot-ready scenario data
    api          Live Open-Meteo data; warns and falls back to simulation if offline
    hardware     Physical Vernier sensor over a simulated mesh; falls back if absent
    leaf         Pico 2 W leaf node (docs/leaf_node.md) over the live API mesh
    leaf-bench   Pico 2 W leaf node over the digital twin, for a live demo
    auto         Detect hardware -> else API -> else simulation (plus a configured leaf)

Examples
--------
    python run.py --mode simulation
    python run.py --mode demo --scenario flood
    python run.py --mode demo --scenario flood --judge-mode
    python run.py --mode api
    python run.py --mode leaf
    python run.py --mode leaf-bench --judge-mode
    python run.py --mode auto
    python run.py --mode demo --scenario heatwave --once   # one cycle, for CI
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

# Force UTF-8 console output so plain-English alerts (with °, —, etc.) render
# identically on Windows, macOS, and the Raspberry Pi.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

sys.path.insert(0, str(Path(__file__).parent))

from ai.anomaly_model import AnomalyDetector
from backend.playbooks import playbook_text
from backend.risk_engine import (
    ALERT_COOLDOWN_SECONDS, compute_all, maybe_alert, run_risk_engine,
)
from data.database import (
    clear_old_data, get_latest_readings_per_node, init_db, insert_alert, insert_readings,
    insert_risk_score, record_run_start,
)
from sensors import create_adapter
from sensors.api_adapter import ApiUnavailable
from sensors.base import MEASUREMENT_FIELDS, utc_now_iso
from simulation.scenarios import SCENARIOS

DEMO_CONTROL_PATH = Path(__file__).parent / "data" / "demo_control.json"

# Judge mode freezes the simulation clock so every refresh shows the same state.
_JUDGE_TICK = 0.0


def git_commit_hash() -> str | None:
    """Return the current git commit hash, or None. Local-only, never networks."""
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(Path(__file__).parent),
            capture_output=True, text=True, timeout=5,
        )
        if out.returncode == 0:
            return out.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def _write_scenario(scenario: str) -> None:
    DEMO_CONTROL_PATH.parent.mkdir(parents=True, exist_ok=True)
    DEMO_CONTROL_PATH.write_text(json.dumps({"scenario": scenario}))


def _read_scenario(default: str) -> str:
    """Read the active scenario from the control file, or return the default.

    The dashboard writes this file, so the value is only honoured when the file
    holds an object whose "scenario" names a scenario we actually know. Any
    other shape falls back rather than reaching the simulation engine.
    """
    try:
        if DEMO_CONTROL_PATH.exists():
            control = json.loads(DEMO_CONTROL_PATH.read_text())
            if isinstance(control, dict):
                scenario = control.get("scenario")
                if isinstance(scenario, str) and scenario in SCENARIOS:
                    return scenario
    except (ValueError, OSError, RecursionError):      # no JSON, no text at all, or no file to read
        pass
    return default


def _banner(mode: str, scenario: str, judge: bool, source: str, notes: list[str]) -> None:
    print("=" * 60)
    print("  Climate Mesh — Decentralised Climate Early-Warning Mesh")
    print("=" * 60)
    print(f"  Mode:        {mode}")
    print(f"  Scenario:    {scenario}")
    print(f"  Judge mode:  {'on (deterministic, screenshot-stable)' if judge else 'off'}")
    print(f"  Data source: {source.upper()}")
    for n in notes:
        print(f"   - {n}")
    print("-" * 60)


def flag_missing_numbers(readings: list[dict]) -> list[dict]:
    """Flag a reading "missing" if any of its numbers is not one, whatever adapter made it.

    The engine scores "no number" as 0, which reads as calm.
    """
    return [r if all(math.isfinite(r[field]) for field in MEASUREMENT_FIELDS)
            else dict(r, quality_flag="missing") for r in readings]


def raise_sensor_alerts(adapter, raised: dict, now: float) -> int:
    """Alert "check the sensor" for every sensor its adapter has lost; returns how many.

    ``raised`` remembers when each message last went out, so it repeats only after
    the usual cooldown. The severity "info" ranks below the engine's own alerts:
    a lost sensor can never hold back the "sensor-check" of one that sees a flood.
    """
    count = 0
    for problem in getattr(adapter, "sensor_problems", list)():
        if now - raised.get(problem, -math.inf) < ALERT_COOLDOWN_SECONDS:
            continue
        raised[problem] = now
        node_id, message = problem
        insert_alert(node_id, "sensor-check", message, "info", scenario="observed",
                     playbook=playbook_text("sensor-check"), source="hardware",
                     is_simulated=False)
        count += 1
    return count


def run_once(adapter, detector, scenario: str, tick: float) -> dict:
    """Run a single read -> risk -> alert cycle. Returns a small summary."""
    readings = flag_missing_numbers(adapter.read_all(scenario, tick))
    insert_readings(readings)
    latest = get_latest_readings_per_node()
    results = compute_all(latest, detector)
    by_id = {r["node_id"]: r for r in results}
    alerts = raise_sensor_alerts(adapter, {}, time.monotonic())
    for reading in latest:
        risk = by_id[reading["node_id"]]
        insert_risk_score(risk)
        if maybe_alert(reading, risk):
            alerts += 1
    avg = sum(r["score"] for r in results) / len(results) if results else 0.0
    unread = sum(r["quality_flag"] in ("stale", "missing") for r in latest)
    return {"nodes": len(readings), "avg_risk": round(avg, 1), "alerts": alerts,
            "no_good_reading": unread}


async def _sensor_loop(adapter, default_scenario: str, judge: bool, interval: float):
    """Read every node each ``interval`` seconds and store the readings.

    The scenario always follows the dashboard's control file (judge mode
    freezes the simulation clock, not the scenario picker, so a judge can
    still click between scenarios and get the same deterministic frame for
    each). A live source that fails mid-run never takes the engine down: the
    last good readings are re-stamped ``quality_flag="stale"`` and the loop
    tries again next tick.
    """
    start = time.time()
    last_good: list[dict] = []
    raised: dict = {}
    while True:
        scenario = _read_scenario(default_scenario)
        tick = _JUDGE_TICK if judge else (time.time() - start)
        try:
            # Live HTTP reads block for up to 2 x 8 s; keep them off the loop
            # so the risk engine and dashboard data never stall behind them.
            readings = await asyncio.to_thread(adapter.read_all, scenario, tick)
            last_good = readings
        except ApiUnavailable as e:
            if not last_good:
                print(f"[Sensors] live read failed ({e}); retrying next tick")
                await asyncio.sleep(interval)
                continue
            print(f"[Sensors] live read failed ({e}); re-using last readings as STALE")
            readings = [dict(r, quality_flag="stale", timestamp=utc_now_iso())
                        for r in last_good]
        insert_readings(flag_missing_numbers(readings))
        raise_sensor_alerts(adapter, raised, time.monotonic())
        await asyncio.sleep(interval)


async def _cleanup_loop():
    while True:
        await asyncio.sleep(300)
        clear_old_data(minutes=30)


def loop_interval(adapter, source: str) -> float:
    """Seconds between reads: an adapter may set its own (the leaf node polls
    every 2 s and asks the live API only once a minute itself)."""
    return getattr(adapter, "poll_interval_s", None) or (60.0 if source == "api" else 2.0)


async def main_async(args, adapter, detector, source: str, notes: list[str]):
    scenario = args.scenario or "normal"
    interval = loop_interval(adapter, source)
    _banner(args.mode, scenario, args.judge_mode, source, notes)
    print("[System] Open the dashboard in another terminal:")
    print("         python -m streamlit run dashboard/app.py")
    print("-" * 60)
    try:
        await asyncio.gather(
            _sensor_loop(adapter, scenario, args.judge_mode, interval),
            run_risk_engine(detector),
            _cleanup_loop(),
        )
    finally:
        adapter.cleanup()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Climate Mesh launcher")
    p.add_argument("--mode", default="simulation",
                   choices=["simulation", "demo", "api", "hardware", "leaf", "leaf-bench",
                            "auto"],
                   help="data source mode (default: simulation)")
    p.add_argument("--scenario", default="normal", choices=list(SCENARIOS),
                   help="demo scenario (default: normal)")
    p.add_argument("--judge-mode", action="store_true",
                   help="deterministic, screenshot-stable state for judges")
    p.add_argument("--once", action="store_true",
                   help="run a single read/risk cycle and exit (for CI/tests)")
    p.add_argument("--seed", type=int, default=1234, help="deterministic seed")
    p.add_argument("--ai-training", default="synthetic",
                   choices=["synthetic", "historical", "auto"],
                   help="AnomalyDetector training data source. 'synthetic' "
                        "(default) is offline/deterministic; 'historical'/'auto' "
                        "use the Open-Meteo archive and fall back to synthetic "
                        "if it is unavailable.")
    return p


def wants_deterministic_data(mode: str, judge_mode: bool) -> bool:
    """Judge mode promises screenshot-stable data, so it must use the seeded
    demo generator even when the mode is plain ``simulation``. Live modes
    (api/hardware/auto) keep their real values; judge mode only freezes the
    clock for them."""
    return mode == "demo" or (judge_mode and mode == "simulation")


def install_signal_handlers() -> None:
    """Make Ctrl-C and SIGTERM stop the engine cleanly, closing the sensor.

    A process started in the background by a non-interactive shell inherits
    SIGINT *ignored*, so ``kill -INT`` (pi_day's stop) never reached it; and
    SIGTERM (``systemctl stop``, ``kill``) ended it without closing the Vernier
    device. Both now take the normal Ctrl-C path.
    """
    if threading.current_thread() is not threading.main_thread():
        return
    signal.signal(signal.SIGINT, signal.default_int_handler)
    signal.signal(signal.SIGTERM, lambda signum, frame: signal.raise_signal(signal.SIGINT))


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    install_signal_handlers()
    adapter = None
    try:
        demo = wants_deterministic_data(args.mode, args.judge_mode)
        init_db()

        detector = AnomalyDetector().train(mode=args.ai_training, quiet=args.once)
        adapter, notes = create_adapter(args.mode, demo=demo, seed=args.seed)
        source = getattr(adapter, "source", "simulation")
        scenario = args.scenario or "normal"
        _write_scenario(scenario)
        record_run_start(
            args.mode, scenario, args.judge_mode, source, " | ".join(notes),
            seed=args.seed, commit_hash=git_commit_hash(),
            training_mode=detector.training_mode,
        )

        if args.once:
            tick = _JUDGE_TICK if args.judge_mode else 5.0
            summary = run_once(adapter, detector, scenario, tick)
            adapter.cleanup()
            print(f"[once] mode={args.mode} scenario={scenario} source={source} "
                  f"nodes={summary['nodes']} avg_risk={summary['avg_risk']} "
                  f"alerts={summary['alerts']} no_good_reading={summary['no_good_reading']}")
            return 0

        asyncio.run(main_async(args, adapter, detector, source, notes))
    except KeyboardInterrupt:
        # Ctrl-C anywhere (model training, the API probe, the main loop) is a
        # normal way to stop a demo, not an error worth a traceback.
        print("\n[System] Shutting down.")
        if adapter is not None:
            adapter.cleanup()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
