"""Fetch the leaf node's diary onto this computer: only what is new, nothing twice.

    python scripts/leaf_collect.py --address 192.168.1.50   # the first time
    python scripts/leaf_collect.py                          # whenever you are at home

The leaf writes a line every five minutes (firmware/leaf_node/leaf_diary.py) and
keeps about 114 days of them. This asks it for the lines after the last one it
has, in portions, and says in one line what came and where the gaps are. The
lines go to leaf_diary/diary.csv. That folder is git-ignored: it holds the
leaf's address and, for scripts/leaf_compare.py, where the leaf stands.

diary.csv is replaced in one step, so a cut connection or a crash leaves the old
file. ``time_utc`` is the end of the five minutes. ``time_from`` says who told
the time: ``node`` (its clock was set), ``run`` (worked out from a later line of
the same start-up), ``laptop`` (from this computer's clock, for the start-up
that was still running) or nothing, when nobody can know.

Exit code 0: all is here. 1: the leaf did not answer, or not to the end.
2: the answer or diary.csv is not usable. Needs only Python itself.
"""

from __future__ import annotations

import argparse
import csv
import http.client
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

FOLDER = Path(__file__).resolve().parent.parent / "leaf_diary"      # private and git-ignored
CSV_NAME, SETTINGS_NAME = "diary.csv", "settings.json"
FIELDS = ("diary", "line", "time_utc", "time_from", "boot", "uptime_s", "tips", "distance_cm",
          "depth_cm", "pings_good", "pings", "distance_state", "rain_switch")
COLUMNS = "line,utc,boot,uptime_s,tips,distance_cm,depth_cm,pings_good,pings,states"
WIDTH = 64
LINE = re.compile(rb" *(\d+), *(\d*), *(\d+), *(\d+), *(\d+), *(\d+\.\d)?, *(\d+\.\d)?,"
                  rb" *(\d+), *(\d+),([-osecf])([os])\n")
STATES = {"o": "ok", "s": "no_signal", "e": "no_echo", "c": "too_close", "f": "too_far",
          "-": "not_measured"}
LARGEST_ANSWER = 65536
ADDRESS = re.compile(r"[A-Za-z0-9.-]{1,253}(:[0-9]{1,5})?")
UTC = timezone.utc


class LeafAway(Exception):
    """Nobody answered, or the answer was cut off."""


class NotADiary(Exception):
    """An answer or a file that is not what it should be."""


# --- Asking the leaf ----------------------------------------------------------------

def ask(address: str, path: str, timeout: float = 5.0) -> tuple[int, bytes]:
    """GET ``path`` from the leaf: the status and the whole body, or LeafAway."""
    host, _, port = address.partition(":")
    connection = http.client.HTTPConnection(host, int(port or 80), timeout=timeout)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        body = response.read(LARGEST_ANSWER + 1)
        length = response.getheader("Content-Length", "")
        if len(body) > LARGEST_ANSWER:
            raise NotADiary("the answer is far too long")
        if response.status == 200 and length != str(len(body)):
            raise LeafAway("the answer was cut off")
        return response.status, body
    except (OSError, http.client.HTTPException) as error:
        raise LeafAway(str(error) or type(error).__name__) from None
    finally:
        connection.close()


def fetch(address: str, start: int) -> tuple[dict, list[bytes]]:
    """One portion of the diary from line ``start`` on: what the leaf says of it, and the lines."""
    for attempt in range(3):
        try:
            status, body = ask(address, f"/log?from={start}")
            break
        except LeafAway:
            if attempt == 2:
                raise
    if status == 404:
        raise NotADiary("this leaf keeps no diary yet: update it with scripts/leaf_update.py")
    head, _, rest = body.partition(b"\n")
    try:
        info = json.loads(head)
        whole = [info[key] for key in ("from", "lines", "first", "last", "boot", "uptime_s")]
        good = (status == 200 and all(type(n) is int and n >= 0 for n in whole)
                and info["columns"] == COLUMNS and len(rest) == info["lines"] * WIDTH
                and (info["diary"] is None or re.fullmatch(r"[0-9a-f]{8}", info["diary"])))
    except (ValueError, KeyError, TypeError):
        good = False
    if not good:
        raise NotADiary(f"the answer is not a leaf's diary (HTTP {status})")
    return info, [rest[i:i + WIDTH] for i in range(0, len(rest), WIDTH)]


def parse(raw: bytes, diary: str, number: int) -> dict | None:
    """A line of the diary as a row of the CSV; None if it is damaged or not that number."""
    match = LINE.fullmatch(raw)
    if not match or int(match[1]) != number:
        return None
    cells = [(cell or b"").decode() for cell in match.groups()]
    return {"diary": diary, "line": number, "time_utc": iso(int(cells[1])) if cells[1] else "",
            "time_from": "node" if cells[1] else "", "boot": int(cells[2]),
            "uptime_s": int(cells[3]), "tips": int(cells[4]), "distance_cm": cells[5],
            "depth_cm": cells[6], "pings_good": int(cells[7]), "pings": int(cells[8]),
            "distance_state": STATES[cells[9]],
            "rain_switch": "ok" if cells[10] == "o" else "stuck_closed"}


# --- The file ----------------------------------------------------------------------------

def iso(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def when(row: dict) -> datetime | None:
    """The end of the row's five minutes, or None when nobody knows it."""
    text = row["time_utc"]
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC) if text else None


def read_rows(path: Path) -> list[dict]:
    """The rows of diary.csv in order; an empty list if there is no file yet."""
    try:
        with open(path, newline="", encoding="utf-8") as file:
            rows = list(csv.DictReader(file))
        for row in rows:
            if tuple(row) != FIELDS:
                raise ValueError
            for name in ("line", "boot", "uptime_s", "tips", "pings_good", "pings"):
                row[name] = int(row[name])
            when(row)
    except FileNotFoundError:
        return []
    except (ValueError, TypeError, csv.Error):
        raise NotADiary(f"{path} was changed by another program and cannot be read: move it "
                        "away and run this again; the leaf still has its lines") from None
    return rows


def write_rows(path: Path, rows: list[dict]) -> None:
    """Replace the file in one step."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    with open(temporary, "w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, FIELDS)
        writer.writeheader()
        writer.writerows(rows)
        file.flush()
        os.fsync(file.fileno())
    try:
        os.replace(temporary, path)
    except PermissionError:
        raise NotADiary(f"{path} is open in another program: close it and run this again; "
                        "nothing was lost, the leaf still has its lines") from None


def fill_times(rows: list[dict], info: dict | None = None, now: float = 0.0) -> None:
    """Give the lines written before the clock was set their time.

    Within one start-up the seconds since power-on tie every line to the lines
    that have a time. ``info`` is the leaf's last answer and ``now`` this
    computer's time then: they tie the start-up that is still running.
    """
    known: dict = {}
    for row in rows:
        if row["time_from"] == "node":
            known.setdefault((row["diary"], row["boot"]), row)
    for row in rows:
        if row["time_from"] not in ("", "laptop"):
            continue
        run = (row["diary"], row["boot"])
        if run in known:
            first = known[run]
            seconds = when(first).timestamp() - first["uptime_s"] + row["uptime_s"]
            row["time_utc"], row["time_from"] = iso(seconds), "run"
        elif not row["time_from"] and info and run == (info["diary"], info["boot"]):
            row["time_utc"] = iso(now - info["uptime_s"] + row["uptime_s"])
            row["time_from"] = "laptop"


def seconds_covered(before: dict | None, row: dict) -> int:
    """How far back a line reaches when it does not follow the one before it.

    The first line of a start-up holds everything since power-on. After lost lines nobody knows
    which one was the first, so a line then stands for its own five minutes and no more.
    """
    new_diary = before is None or before["diary"] != row["diary"]
    first = (row["line"] == 1 if new_diary
             else row["line"] == before["line"] + 1 and row["boot"] != before["boot"])
    return row["uptime_s"] if first else min(300, row["uptime_s"])


def gaps(rows: list[dict]) -> list[dict]:
    """Where the leaf counted nothing, or its lines are gone: from, to, why, and the row after."""
    found = []
    for before, after in zip(rows, rows[1:]):
        if before["diary"] != after["diary"]:
            why = "a new diary"
        elif after["line"] != before["line"] + 1:
            missing = after["line"] - before["line"] - 1
            why = f"{missing} {'line' if missing == 1 else 'lines'} lost"
        elif before["boot"] != after["boot"]:
            why = "power off or restart"
        else:
            continue
        end = when(after)
        if end:
            end -= timedelta(seconds=seconds_covered(before, after))
        found.append({"start": when(before), "end": end, "why": why, "row": after})
    return found


# --- One run -----------------------------------------------------------------------------

def collect(rows: list[dict], address: str, now=None) -> tuple[dict, list[int], str | None]:
    """Add everything new to ``rows``. Returns the leaf's last answer, the numbers of damaged
    lines, and why it stopped early (None if it did not)."""
    now = now or (lambda: datetime.now(UTC).timestamp())
    last = {}
    for row in rows:
        last[row["diary"]] = row["line"]
    diary = rows[-1]["diary"] if rows else None
    info, damaged = None, []
    while True:
        start = last.get(diary, 0) + 1
        try:
            answer, lines = fetch(address, start)
        except LeafAway as error:
            if info is None:
                raise
            return info, damaged, str(error)
        if answer["diary"] != diary:                 # another diary than the last time:
            diary = answer["diary"]                  # ask again, from the right line of it
            continue
        info = answer
        if not lines:
            break
        for number, raw in enumerate(lines, info["from"]):
            row = parse(raw, diary, number)
            if row:
                rows.append(row)
            else:
                damaged.append(number)
        last[diary] = info["from"] + len(lines) - 1
        fill_times(rows, info, now())
    fill_times(rows, info, now())
    return info, damaged, None


def local(moment: datetime | None) -> str:
    return f"{moment.astimezone():%d %b %H:%M}" if moment else "an unknown time"


def summary(rows: list[dict], new: list[dict], info: dict, damaged: list[int]) -> str:
    """What came and where the gaps are, in one line, in this computer's time."""
    if new:
        text = (f"{len(new)} new {'line' if len(new) == 1 else 'lines'}, "
                f"{local(when(new[0]))} to {local(when(new[-1]))}; {len(rows)} in all")
    else:
        since = f" since {local(when(rows[-1]))}" if rows else ""
        text = f"nothing new{since}; {len(rows)} lines in all"
    fresh = {id(row) for row in new}
    holes = [gap for gap in gaps(rows) if id(gap["row"]) in fresh]
    if rows and new and new[0] is rows[0] and new[0]["line"] > 1:
        holes.insert(0, {"start": None, "end": when(new[0]),
                         "why": f"{new[0]['line'] - 1} older lines already overwritten"})
    if holes:
        shown = "; ".join(f"{local(g['start'])} to {local(g['end'])} ({g['why']})"
                          for g in holes[:4])
        more = f" and {len(holes) - 4} more" if len(holes) > 4 else ""
        text += f". Gaps: {shown}{more}"
    elif new:
        text += ", no gaps"
    if damaged:
        text += f". Damaged and left out: {', '.join(map(str, damaged[:5]))}"
    if info.get("utc") is None:
        text += ". The leaf's clock is not set"
    if info.get("problem"):
        text += f". The leaf could not write {info.get('write_errors')} times ({info['problem']})"
    return text + "."


def load_settings(folder: Path) -> dict:
    try:
        settings = json.loads((folder / SETTINGS_NAME).read_text(encoding="utf-8"))
        return settings if isinstance(settings, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(folder: Path, settings: dict) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    temporary = folder / (SETTINGS_NAME + ".tmp")
    temporary.write_text(json.dumps(settings, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary, folder / SETTINGS_NAME)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Fetch what is new in the leaf node's diary.")
    parser.add_argument("--address", help="the leaf's address, such as 192.168.1.50; it is "
                                          "remembered (at first: climate-leaf.local)")
    parser.add_argument("--folder", type=Path, default=FOLDER, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    settings = load_settings(args.folder)
    address = args.address or settings.get("address") or "climate-leaf.local"
    if not ADDRESS.fullmatch(address):
        parser.error("the address must be like 192.168.1.50 or climate-leaf.local")
    path = args.folder / CSV_NAME
    try:
        rows = read_rows(path)
        had = len(rows)
        info, damaged, stopped = collect(rows, address)
        if len(rows) > had:
            write_rows(path, rows)
        settings.update({"address": address, "mm_per_tip": info.get("mm_per_tip")})
        save_settings(args.folder, settings)
    except LeafAway as error:
        print(f"Leaf diary: no answer from {address} ({error}). Nothing was changed. Is this "
              "computer on the leaf's Wi-Fi, and does the leaf have power?")
        return 1
    except NotADiary as error:
        print(f"Leaf diary: {error}.")
        return 2
    print("Leaf diary: " + summary(rows, rows[had:], info, damaged))
    if stopped:
        print(f"The leaf stopped answering before the end ({stopped}): run this again for the rest.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
