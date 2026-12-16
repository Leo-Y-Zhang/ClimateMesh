"""Check the leaf node's depth reading against a ruler: a static bench test.

    python scripts/leaf_depth_check.py
    python scripts/leaf_depth_check.py --levels 0,2,4,6,8,10 --readings 5 --address 192.168.1.50

The method follows the static tests in Bond, S., Ogundipe, F., Naz, F., Brown,
H. and Keevil, G. (2026) "Creating a digital smart flood warning system for
surface water flooding in West Yorkshire: Laboratory Report", V1.0,
University of Leeds (iCASP): set known water depths, take several readings at
each, call the error the mean sensor depth minus the reference depth, and
report the mean error, standard deviation and range for each level. Still
water only. docs/leaf_node.md, "Check the depth sensor against a ruler", has
the bench steps.

At each level the script waits for Enter. If the ruler shows a slightly
different depth from the planned one, type that depth before pressing Enter.
It then records separate measurements from the leaf's GET /reading and, at
the end, writes depth_check.md, depth_check.json and depth_check.png
(sensor depth against ruler depth, with the 1:1 line) to
evidence/leaf-depth/<UTC date and time>/.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sensors.leaf_adapter import (
    LeafConfig, LeafError, address_problem, fetch, load_config, parse_payload,
)

METHOD = ("Water depths set with a ruler in a straight-sided tub, still water only. "
          "Error = mean sensor depth minus ruler depth. Modelled on the static tests in "
          "Bond et al. (2026), Creating a digital smart flood warning system for surface "
          "water flooding in West Yorkshire: Laboratory Report, V1.0, University of Leeds "
          "(iCASP). A bench check of this leaf, not a certified calibration.")


def collect(levels, per_level, read, ask=input, say=print, pause=time.sleep):
    """Record ``per_level`` separate measurements at each depth in ``levels``.

    ``read`` returns the leaf's validated reading (or raises LeafError).
    Measurements are told apart by their sequence number, so a reading the
    leaf has already served is never counted twice.
    """
    results, last_seq = [], None
    for number, planned in enumerate(levels, 1):
        say(f"\nLevel {number} of {len(levels)}: {planned:g} cm")
        say("  Set the water to this depth on the ruler and wait until the surface is still.")
        reference = None
        while reference is None:
            answer = ask("  Press Enter to measure (or type the depth the ruler shows, in cm): ")
            try:
                reference = float(answer) if answer.strip() else float(planned)
            except ValueError:
                say("  That is not a number of centimetres; try again.")
                continue
            if not 0 <= reference <= 500:
                say("  That depth is outside 0 to 500 cm; try again.")
                reference = None
        depths, seqs, failed, waits = [], [], 0, 0
        while len(depths) < per_level and failed < 3 * per_level:
            try:
                reading = read()
            except LeafError as error:
                failed += 1
                say(f"  no reading ({error}); trying again")
                pause(2)
                continue
            if reading["seq"] == last_seq:    # not measured again yet: wait for it
                waits += 1
                if waits >= 40:               # 20 s with no new measurement
                    failed, waits = failed + 1, 0
                    say("  the leaf is not taking new measurements; still waiting")
                pause(0.5)
                continue
            last_seq, waits = reading["seq"], 0
            if reading["depth_cm"] is None:
                failed += 1
                say(f"  measurement {reading['seq']} has no depth "
                    f"({reading['health']['distance']}); trying again")
                continue
            depths.append(reading["depth_cm"])
            seqs.append(reading["seq"])
            say(f"  reading {len(depths)} of {per_level}: {reading['depth_cm']:.1f} cm")
        results.append({"planned_cm": float(planned), "reference_cm": reference,
                        "readings_cm": depths, "seqs": seqs, "failed_attempts": failed})
    return results


def summarise(levels):
    """Mean error, SD and error range for each level, and for all readings together."""
    rows, errors = [], []
    for level in levels:
        depths, reference = level["readings_cm"], level["reference_cm"]
        level_errors = [d - reference for d in depths]
        errors += level_errors
        rows.append({
            "reference_cm": reference,
            "n": len(depths),
            "mean_cm": statistics.fmean(depths) if depths else None,
            "mean_error_cm": statistics.fmean(level_errors) if depths else None,
            "sd_cm": statistics.stdev(depths) if len(depths) > 1 else None,
            "error_min_cm": min(level_errors) if depths else None,
            "error_max_cm": max(level_errors) if depths else None,
            "failed_attempts": level["failed_attempts"],
        })
    overall = {
        "n": len(errors),
        "mean_error_cm": statistics.fmean(errors) if errors else None,
        "sd_error_cm": statistics.stdev(errors) if len(errors) > 1 else None,
        "error_min_cm": min(errors) if errors else None,
        "error_max_cm": max(errors) if errors else None,
    }
    return rows, overall


def _cm(value, signed=False, digits=2):
    if value is None:
        return "n/a"
    return f"{value:+.{digits}f}" if signed else f"{value:.{digits}f}"


def markdown(meta, rows, overall) -> str:
    lines = [
        "# Leaf node depth check (static)", "",
        f"{meta['created_utc'][:16].replace('T', ' ')} UTC. Leaf {meta['address']} "
        f"({meta['board']}), dry baseline {meta['dry_distance_cm']:g} cm, "
        f"{meta['readings_per_level']} readings per level.", "",
        METHOD, "",
        "| Ruler depth (cm) | Readings | Mean sensor depth (cm) | Mean error (cm) | SD (cm) "
        "| Error range (cm) |",
        "|---:|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        lines.append(f"| {row['reference_cm']:.1f} | {row['n']} | {_cm(row['mean_cm'])} | "
                     f"{_cm(row['mean_error_cm'], True)} | {_cm(row['sd_cm'])} | "
                     f"{_cm(row['error_min_cm'], True)} to {_cm(row['error_max_cm'], True)} |")
    lines.append(f"| All levels | {overall['n']} | | {_cm(overall['mean_error_cm'], True)} | "
                 f"{_cm(overall['sd_error_cm'])} | {_cm(overall['error_min_cm'], True)} to "
                 f"{_cm(overall['error_max_cm'], True)} |")
    failed = sum(row["failed_attempts"] for row in rows)
    lines += ["", f"Measurements with no depth, retried: {failed}. The SD in the last row is "
                  "of all the errors together.", "",
              "![Sensor depth against ruler depth](depth_check.png)", ""]
    return "\n".join(lines)


def figure(levels, rows, path: Path) -> None:
    """Sensor depth against ruler depth: each reading, each level's mean and SD, the 1:1 line."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    blue, ink, muted, grid = "#257de0", "#191919", "#666666", "#e6e6e6"
    measured = [r for r in rows if r["n"]]
    top = max([lvl["reference_cm"] for lvl in levels]
              + [d for lvl in levels for d in lvl["readings_cm"]] + [1.0]) * 1.1
    fig, ax = plt.subplots(figsize=(6.4, 5.6), dpi=150)
    ax.plot([0, top], [0, top], linestyle=(0, (4, 3)), linewidth=1.2, color=muted, zorder=1)
    ax.annotate("1:1, sensor = ruler", xy=(top * 0.97, top * 0.97), xytext=(-4, -12),
                textcoords="offset points", ha="right", color=muted, fontsize=8, rotation=0)
    xs = [lvl["reference_cm"] for lvl in levels for _ in lvl["readings_cm"]]
    ys = [d for lvl in levels for d in lvl["readings_cm"]]
    ax.scatter(xs, ys, s=18, facecolors="none", edgecolors=blue, linewidths=0.9, alpha=0.7,
               label="each reading", zorder=2)
    ax.errorbar([r["reference_cm"] for r in measured], [r["mean_cm"] for r in measured],
                yerr=[r["sd_cm"] or 0.0 for r in measured], fmt="o", markersize=5,
                color=blue, ecolor=blue, elinewidth=1.2, capsize=3, label="mean ± 1 SD",
                zorder=3)
    ax.set_xlim(0, top)
    ax.set_ylim(0, top)
    ax.set_aspect("equal")
    ax.set_xlabel("Ruler depth (cm)", color=ink, fontsize=9)
    ax.set_ylabel("Sensor depth (cm)", color=ink, fontsize=9)
    ax.set_title("Leaf node depth against a ruler (still water)", color=ink, fontsize=11,
                 loc="left")
    ax.grid(color=grid, linewidth=0.6)
    ax.set_axisbelow(True)
    ax.tick_params(colors=muted, labelsize=8)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color("#b3b3b3")
    ax.legend(loc="upper left", frameon=False, fontsize=8, labelcolor=ink)
    fig.tight_layout()
    fig.savefig(path, metadata={"Software": None})
    plt.close(fig)


def write_outputs(out_dir: Path, meta: dict, levels: list) -> dict:
    rows, overall = summarise(levels)
    out_dir.mkdir(parents=True, exist_ok=True)
    report = {"method": METHOD, **meta, "levels": [{**lvl, **row} for lvl, row in zip(levels, rows)],
              "all_levels": overall}
    (out_dir / "depth_check.json").write_bytes(
        (json.dumps(report, indent=2) + "\n").encode("utf-8"))
    (out_dir / "depth_check.md").write_bytes(markdown(meta, rows, overall).encode("utf-8"))
    figure(levels, rows, out_dir / "depth_check.png")
    return report


def main(argv=None, ask=input, say=print, pause=time.sleep) -> int:
    parser = argparse.ArgumentParser(description="Check the leaf's depth against a ruler.")
    parser.add_argument("--address", help="the leaf's address (default: data/sensor_config.json)")
    parser.add_argument("--levels", default="0,2,4,6,8,10",
                        help="ruler depths in cm, in the order you will set them")
    parser.add_argument("--readings", type=int, default=5, help="readings per level (2 to 50)")
    parser.add_argument("--out", type=Path, help="folder for the results")
    args = parser.parse_args(argv)
    try:
        levels = [float(v) for v in args.levels.split(",")]
    except ValueError:
        say("--levels must be numbers separated by commas, such as 0,2,4,6,8,10")
        return 2
    if not 2 <= args.readings <= 50 or not levels:
        say("--readings must be 2 to 50, with at least one level")
        return 2
    config, reason = load_config()
    address = args.address or (config.address if config else None)
    if not address or address_problem(address):
        say(f"No usable leaf address ({address_problem(address) if address else reason}).")
        say("Use --address 192.168.1.50 or set leaf_node.address in data/sensor_config.json.")
        return 1
    leaf = LeafConfig(address, config.node_id if config else "REGENTS-CANAL")

    def read():
        return parse_payload(fetch(leaf.host, leaf.port, leaf.timeout_s))

    try:
        first = read()
    except LeafError as error:
        say(f"The leaf at {address} did not give a reading: {error}")
        say("Run python scripts/leaf_check.py for help.")
        return 1
    say(f"Leaf at {address} ({first['board']}): dry baseline {first['dry_distance_cm']:g} cm.")
    say("Use still water in a straight-sided tub, the sensor centred above it.")
    created = datetime.now(timezone.utc)
    results = collect(levels, args.readings, read, ask, say, pause)
    meta = {"created_utc": created.isoformat(timespec="seconds"), "address": address,
            "board": first["board"], "boot_id": first["boot_id"],
            "dry_distance_cm": first["dry_distance_cm"], "readings_per_level": args.readings}
    out_dir = args.out or ROOT / "evidence" / "leaf-depth" / created.strftime("%Y%m%d-%H%M%S")
    report = write_outputs(out_dir, meta, results)
    overall = report["all_levels"]
    say(f"\nMean error {_cm(overall['mean_error_cm'], True)} cm over {overall['n']} readings "
        f"(range {_cm(overall['error_min_cm'], True)} to {_cm(overall['error_max_cm'], True)} cm).")
    say(f"Wrote depth_check.md, depth_check.json and depth_check.png to {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
