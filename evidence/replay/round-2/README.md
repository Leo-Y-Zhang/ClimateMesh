# Preserved round-2 evidence

Round 2 was the shipped scoring before round 3 (smog on the UK Daily Air Quality Index and one-band bounded escalation). Its twelve replay outputs, ablation, AI feature diagnostics, calibration summary and command logs (`checks/`) were moved here unchanged before round 3 replaced the top-level outputs. The four event outputs, plain JSON at the top level before, are stored as deterministic gzip of exactly the same bytes; the eight held-out week outputs are byte-for-byte copies. `sha256.json` pins every preserved file, and `tests/test_recorded_calibration.py` checks it.

`commit.txt` names the round-2 commit in this repository's history. Round 3 added a pollutant block to every fixture and changed no existing key, so the round-2 code still reproduces all twelve outputs byte for byte from the current fixtures:

```bash
python scripts/reproduce_round2.py --out out/round-2-check
```

The same script, with `--extra EVENT`, replays the round-2 code on the 2025 test weeks after the round-3 lock, for comparison only. Any `holdout-2025-*-grid.json.gz` here was generated that way, afterwards, with the unchanged round-2 code: it is a comparison output, not a preserved one, although `sha256.json` pins it too. See `docs/replay_report.md`.
