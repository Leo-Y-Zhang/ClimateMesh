"""One-shot check of the Pico 2 W leaf node: does it answer, and what does the hub make of it?

    python scripts/leaf_check.py                          # the address in data/sensor_config.json
    python scripts/leaf_check.py --address 192.168.1.50   # any address, before configuring it

It asks the leaf for GET /reading once, through the same code the engine
uses, and prints the leaf's answer, whether it passed the hub's checks, and
the reading its node would get. The last line says LEAF NODE LIVE or
NO VALID ANSWER. Exit code 0 when live, 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config.nodes import NODES_BY_ID
from sensors.base import MEASUREMENT_FIELDS
from sensors.leaf_adapter import (
    LeafConfig, LeafError, LeafNodeAdapter, address_problem, depth_problem, fetch,
    leaf_water_level, load_config, london_today, parse_payload,
)
from sensors.simulated_adapter import SimulatedAdapter

LIVE = "LEAF NODE LIVE"
NO_ANSWER = "NO VALID ANSWER"
HINTS = (
    "Is the leaf powered? Its LED blinks while it joins Wi-Fi, then goes off.",
    "Are the leaf and this computer on the same Wi-Fi? Guest networks often stop",
    "  devices talking to each other; a phone hotspot or home router is fine.",
    "Does http://{address}/reading open in a web browser on this computer?",
    "Is the address right? The leaf prints it on the USB console when it starts.",
)


def check(config: LeafConfig, out=print) -> int:
    """Poll the leaf once and report. Returns 0 if it is live, 1 if not."""
    rule = "-" * 64
    out("=" * 64)
    out("  Climate Mesh - leaf node check")
    out("=" * 64)
    out(f"  Address        : {config.address}")
    out(f"  Stands in for  : {config.node_id}")
    out(rule)
    try:
        body = fetch(config.host, config.port, config.timeout_s)
    except LeafError as error:
        out(f"  RESULT: {NO_ANSWER} - {error}")
        for hint in HINTS:
            out("  " + hint.format(address=config.address))
        return 1
    out("  The leaf's answer:")
    try:
        out("  " + json.dumps(json.loads(body), indent=2).replace("\n", "\n  "))
    except ValueError:
        out("  " + body[:400].decode("utf-8", "replace"))
    out(rule)
    try:
        payload = parse_payload(body)
    except LeafError as error:
        out(f"  RESULT: {NO_ANSWER} - it answered, but failed the hub's checks: {error}")
        return 1

    # The engine's own code path, with the leaf's answer replayed to it once.
    adapter = LeafNodeAdapter(config, SimulatedAdapter(demo=True), fetch_body=lambda: body,
                              status_path=Path(tempfile.gettempdir()) / "leaf_check_status.json")
    reading = next(r for r in adapter.read_all("none", 0.0) if r["node_id"] == config.node_id)
    level, used = leaf_water_level(NODES_BY_ID[config.node_id]["environment"], payload, config,
                                   london_today())
    no_depth = depth_problem(payload)
    depth = (f"none ({no_depth})" if no_depth
             else f"{payload['depth_cm']:.1f} cm (this site floods at {config.flood_depth_cm:g} cm)")
    out("  Checks         : passed")
    out(f"  Water depth    : {depth}")
    out(f"  Rain today     : {payload['rain_today_mm']:.2f} mm ({payload['tips_total']} tips, "
        f"day {payload['rain_day']})")
    out(f"  Water level    : {level:.2f} m, from the {used}")
    out(f"  Reading for {config.node_id}:")
    for field in (*MEASUREMENT_FIELDS, "source", "is_simulated", "quality_flag", "scenario"):
        out(f"    {field:<22} {reading[field]}")
    out(rule)
    if adapter.state == "live":
        out(f"  RESULT: {LIVE}")
        out("  The leaf measures the water level only; the node's other channels")
        out("  are estimates, so the reading is flagged quality_flag='estimated'.")
        return 0
    if no_depth:
        out(f"  RESULT: {NO_ANSWER} - the leaf answered, but it cannot measure the water depth")
        out(f"  ({no_depth}: see Troubleshooting in docs/leaf_node.md).")
        return 1
    out(f"  RESULT: {NO_ANSWER} - the leaf answered, but its reading was measured "
        f"{payload['age_s']:g} s ago, more than the {config.fresh_s:g} s allowed.")
    return 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="One-shot check of the Pico 2 W leaf node.")
    parser.add_argument("--address", help="the leaf's address, such as 192.168.1.50 "
                                          "(default: leaf_node.address in data/sensor_config.json)")
    args = parser.parse_args(argv)
    config, reason = load_config()
    if args.address:
        if address_problem(args.address):
            print(f"{args.address!r}: {address_problem(args.address)}.")
            return 1
        base = config or LeafConfig(args.address, "REGENTS-CANAL")
        config = LeafConfig(args.address, base.node_id, base.dry_depth_cm, base.flood_depth_cm,
                            base.timeout_s, base.fresh_s, base.stale_s)
    if config is None:
        print(f"No leaf node to check: {reason}.")
        print("Put the leaf's address in data/sensor_config.json (leaf_node.address), or run")
        print("  python scripts/leaf_check.py --address 192.168.1.50")
        return 1
    return check(config)


if __name__ == "__main__":
    raise SystemExit(main())
