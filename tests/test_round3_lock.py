"""The round-3 pre-registration lock still describes the code that scored 2025.

evidence/replay/round-3-lock.json was committed and pushed before any 2025
data were fetched or scored. It pins the fifteen files that read, score,
replay and compare the recorded weeks. The one change it allows afterwards is adding the four
predeclared 2025 weeks to EVENTS in scripts/fetch_history.py; removing exactly
those lines must restore the locked bytes.

Round 3.1 changed two locked files outside that permission: the gauge hour
rule in simulation/replay.py and an exactly rounded rain sum in
sensors/history_adapter.py. The changes are declared in
evidence/replay/round-3.1-amendment.json, not written into the lock, and
reversing exactly their replacements must restore the locked bytes, so nothing
else in those files can have changed.
"""
from __future__ import annotations

import calendar
import hashlib
import json
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCK = json.loads((ROOT / "evidence" / "replay" / "round-3-lock.json").read_text(encoding="utf-8"))
AMENDMENT = json.loads((ROOT / "evidence" / "replay" / "round-3.1-amendment.json").read_text(encoding="utf-8"))


def _locked_bytes(path: str) -> bytes:
    data = (ROOT / path).read_bytes()
    if path == "scripts/fetch_history.py":
        for line in LOCK["permitted_additions"][path]:
            data = data.replace((line + "\n").encode("utf-8"), b"")
    if path in AMENDMENT["files"]:
        text = data.decode("utf-8")
        for edit in AMENDMENT["files"][path]:
            assert text.count(edit["amended"]) == 1, edit["amended"]
            text = text.replace(edit["amended"], edit["locked"])
        data = text.encode("utf-8")
    return data


def test_every_locked_file_is_unchanged():
    assert len(LOCK["sha256"]) >= 15
    for path, digest in LOCK["sha256"].items():
        assert hashlib.sha256(_locked_bytes(path)).hexdigest() == digest, path


def test_the_round_3_1_amendment_is_declared_against_this_lock():
    assert AMENDMENT["amends"] == "evidence/replay/round-3-lock.json"
    assert set(AMENDMENT["files"]) == {"simulation/replay.py", "sensors/history_adapter.py"}
    assert set(AMENDMENT["files"]) <= set(LOCK["sha256"])
    assert not set(AMENDMENT["files"]) & set(LOCK["permitted_additions"])
    assert AMENDMENT["disclosure"] and AMENDMENT["scope"] and all(AMENDMENT["files"].values())


def test_test_weeks_are_the_first_full_monday_to_sunday_weeks_of_the_rule():
    expected = []
    for month in (3, 6, 9, 12):
        first = date(2025, month, 1)
        monday = first + timedelta(days=(calendar.MONDAY - first.weekday()) % 7)
        expected.append(f"{monday.isoformat()}..{(monday + timedelta(days=6)).day:02d}")
    assert LOCK["test_weeks"] == expected == [
        "2025-03-03..09", "2025-06-02..08", "2025-09-01..07", "2025-12-01..07"]


def test_permitted_additions_are_exactly_the_declared_weeks():
    from scripts.fetch_history import EVENTS
    lines = LOCK["permitted_additions"]["scripts/fetch_history.py"]
    assert len(lines) == 4
    for line, week in zip(lines, LOCK["test_weeks"]):
        start = week[:10]
        assert f'"holdout-{start}": ("{start}", "{start[:8]}{week[-2:]}"' in line
        if f"holdout-{start}" in EVENTS:  # present once the weeks were fetched
            assert EVENTS[f"holdout-{start}"][:2] == (start, f"{start[:8]}{week[-2:]}")
