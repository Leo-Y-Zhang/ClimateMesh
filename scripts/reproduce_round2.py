"""Replay the round-2 code from this repository's history on the current fixtures.

Round 3 added pollutant concentrations to every fixture and left every other
key unchanged, so the round-2 engine (commit in evidence/replay/round-2/
commit.txt) must reproduce its preserved outputs byte for byte:

    python scripts/reproduce_round2.py --out out/round-2-check

``--extra EVENT`` also replays fixtures the round-2 code never saw (the 2025
test weeks), writing their outputs to ``--out`` for comparison only; they are
generated, not preserved, outputs. Needs Git history; never touches evidence.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from simulation.replay_io import read_json, write_json  # noqa: E402

BASE = ROOT / "evidence" / "replay" / "round-2"
RUNNER = '''
import json, sys
from pathlib import Path
from simulation import replay
out, jobs = Path(sys.argv[1]), json.loads(sys.argv[2])
replay.EVENT_IDS = tuple(sorted({event for event, _ in jobs}))
for event, variant in jobs:
    replay.write_replay(replay.replay(event, variant), out)
'''


def preserved_jobs():
    jobs = []
    for path in sorted(BASE.glob("*.json.gz")):
        stem = path.name.removesuffix(".json.gz")
        if stem.endswith(("-grid", "-gauges")):
            jobs.append(tuple(stem.rsplit("-", 1)))
    return jobs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="separate output directory")
    parser.add_argument("--extra", action="append", default=[],
                        help="also replay this event's grid variant (not compared)")
    args = parser.parse_args()
    out = args.out.resolve()
    if out == BASE or BASE in out.parents:
        parser.error("output must not overwrite the preserved evidence")
    commit = (BASE / "commit.txt").read_text().split()[0]
    archive = subprocess.run(["git", "-c", f"safe.directory={ROOT}", "archive", "--format=tar",
                              commit], cwd=ROOT, check=True, capture_output=True).stdout
    jobs = preserved_jobs()
    extra = [(event, "grid") for event in args.extra]
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".round-2-", dir=ROOT) as temporary:
        source = Path(temporary)
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as tar:
            for member in tar:
                name = PurePosixPath(member.name)
                if not member.isfile() or name.suffix != ".py":
                    continue
                if name.is_absolute() or ".." in name.parts:
                    raise ValueError("unexpected archive path")
                path = source / member.name
                path.parent.mkdir(parents=True, exist_ok=True)
                with tar.extractfile(member) as stream, path.open("wb") as target:
                    shutil.copyfileobj(stream, target)
        fixtures = source / "data" / "history"
        fixtures.mkdir(parents=True, exist_ok=True)
        for event in sorted({event for event, _ in jobs + extra}):
            shutil.copyfile(ROOT / "data" / "history" / f"{event}.json", fixtures / f"{event}.json")
        env = {**os.environ, "PYTHONHASHSEED": "0", "PYTHONDONTWRITEBYTECODE": "1"}
        subprocess.run([sys.executable, "-c", RUNNER, str(out), json.dumps(jobs + extra)],
                       cwd=source, env=env, check=True)
    different = []
    for event, variant in jobs + extra:
        written = next(out.glob(f"{event}-{variant}.json*"))
        target = out / f"{event}-{variant}.json.gz"
        if written != target:
            write_json(read_json(written), target)
            written.unlink()
        if (event, variant) in jobs and target.read_bytes() != (BASE / target.name).read_bytes():
            different.append(target.name)
    if different:
        raise SystemExit(f"FAIL: round-2 outputs differ: {', '.join(different)}")
    print(f"PASS: {len(jobs)} round-2 replays reproduce the preserved outputs byte for byte "
          f"(commit {commit}); {len(extra)} extra replay(s) written to {args.out}")


if __name__ == "__main__":
    main()
