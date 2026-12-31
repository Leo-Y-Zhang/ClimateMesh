"""Small pure formatters shared by the dashboard, kept out of the page module.

``dashboard/app.py`` executes top to bottom the moment it is imported, so
anything defined inside it can only be tested by rendering the whole page.
These four functions decide things a reader acts on -- how old the data is,
what a node is called, and whether the mesh can vouch for a reading -- so they
live here where a unit test can reach them directly.
"""

from __future__ import annotations

import math
import re
import sqlite3
from datetime import datetime, timezone

from config.nodes import NODES_BY_ID
from dashboard.offline_map import BAND_COLOURS


def short_name(name: str) -> str:
    """'Regent's Canal (Little Venice)' -> "Regent's Canal" for labels."""
    return re.sub(r"\s*\(.*\)\s*$", "", str(name))


def node_name(node_id: str) -> str:
    """Friendly place name for a node id, falling back to the id itself."""
    node = NODES_BY_ID.get(node_id)
    return short_name(node["node_name"]) if node else str(node_id)


def age_seconds(timestamp: str) -> float | None:
    """Seconds between a stored UTC timestamp and now, or None if unreadable.

    Rows written before the database stored timezones are treated as UTC,
    which is what they were.
    """
    try:
        stamped = datetime.fromisoformat(timestamp)
    except (TypeError, ValueError):
        return None
    if stamped.tzinfo is None:
        stamped = stamped.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - stamped).total_seconds()


def age_phrase(seconds: float) -> str:
    """'4 s ago' / '3 min ago' / '1 h 05 min ago' -- how old a reading is.

    A dashboard with no clock on it is a dashboard nobody should act on: the
    first question anyone with a building to look after asks is whether the
    number in front of them is from now or from yesterday.
    """
    seconds = max(0.0, float(seconds))
    if seconds < 90:
        return f"{seconds:.0f} s ago"
    if seconds < 5400:
        return f"{seconds / 60:.0f} min ago"
    hours, minutes = divmod(int(seconds // 60), 60)
    return f"{hours} h {minutes:02d} min ago"


# Why the numbers of a place are not a good reading, by quality flag, and the words that
# stand where "SAFE" would: a calm level that nobody measured is never shown as one.
UNREAD = {"stale": "old data", "missing": "no good reading"}
NO_READING = "NO READING"
# The engine renews every place every few seconds, with the live feed once a minute.
OLD_AFTER_S = 120


def mark_old(readings: list[dict], risks: list[dict]) -> list[dict]:
    """The readings, with "stale" for every place that nobody renews any more.

    A row says "ok" for ever, but it was ok only when it was written. If the
    reading of a place or its score is older than two minutes, then its sensor,
    the scoring or the whole engine has stopped. An unreadable time counts as old.
    """
    scored = {r["node_id"]: r.get("timestamp") for r in risks}

    def old(timestamp) -> bool:
        age = age_seconds(timestamp)
        return age is None or abs(age) > OLD_AFTER_S

    return [dict(r, quality_flag="stale") if r["quality_flag"] != "missing" and (
                old(r["timestamp"]) or (r["node_id"] in scored and old(scored[r["node_id"]])))
            else r for r in readings]


def without_an_answer(rows: list[dict]) -> list[str]:
    """Names of the places nobody can speak for now; an all-clear needs an empty list.

    Counted from the good ones: a place that is absent, old, not scored yet or
    holds a level we do not know is in this list, whatever the reason.
    """
    good = {r.get("node_id") for r in rows
            if r.get("quality_flag") in ("ok", "estimated") and r.get("level") in BAND_COLOURS}
    return [node_name(node_id) for node_id in NODES_BY_ID if node_id not in good]


def shown_band(level: str, quality: str | None) -> str:
    """The level as every table, marker, counter and sentence must show it.

    'SAFE' -> 'NO READING' and 'WARNING' -> 'WARNING (old data)' when the data is
    stale or missing; the level itself when the reading is good.
    """
    why = UNREAD.get(quality)
    if not why:
        return level
    return NO_READING if level == "SAFE" else f"{level} ({why})"


def shown_why(row) -> str:
    """The engine's explanation; without a good reading, what it is worth."""
    why = UNREAD.get(row.get("quality_flag"))
    if not why:
        return row["explanation"]
    if row["level"] == "SAFE":
        return ("There is no good reading from here now, so we cannot say that it is safe. "
                "The score is worked out from old or estimated values. Check the sensor.")
    return f"{row['explanation']} This is worked out with {why}: check the sensor too."


def without_a_reading(rows: list[dict]) -> list[str]:
    """Names of the places whose data is flagged "stale" or "missing"."""
    return [node_name(r["node_id"]) for r in rows
            if r.get("quality_flag") in ("stale", "missing")]


def name_list(names: list[str], most: int = 3) -> str:
    """'A', 'A and B', 'A, B, C and 4 more places'."""
    extra = len(names) - most
    parts = names[:most] + ([f"{extra} more place{'' if extra == 1 else 's'}"] if extra > 0 else [])
    return " and ".join(filter(None, [", ".join(parts[:-1]), parts[-1]]))


def no_reading_line(rows: list[dict]) -> str:
    """Warn that a place has no good reading now; "" when every place has one.

    Such a place still has a score and a colour on the map. A calm colour that
    nobody measured is the most dangerous thing this dashboard could show.
    """
    names = without_a_reading(rows)
    if not names:
        return ""
    return (f"**No good reading now from {name_list(names)}.** The score there is old or an "
            "estimate, so SAFE does not mean that it is safe. Check the "
            "sensor and its connection.")


# What can pass by itself, by SQLite's own numbers: a file that is in use, a full disk, no rights.
_PASSES = {sqlite3.SQLITE_PERM, sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_NOMEM,
           sqlite3.SQLITE_READONLY, sqlite3.SQLITE_FULL, sqlite3.SQLITE_CANTOPEN,
           sqlite3.SQLITE_PROTOCOL}
# "Disk error" has many varieties. Only these say that the file itself could not be read back; the
# others come from writing, locking or shared memory, which a full disk is enough for.
_UNREADABLE = {sqlite3.SQLITE_IOERR, sqlite3.SQLITE_IOERR_READ, sqlite3.SQLITE_IOERR_SHORT_READ,
               sqlite3.SQLITE_IOERR_CORRUPTFS, sqlite3.SQLITE_IOERR_DATA}


def database_trouble(problem: Exception, name: str) -> tuple[str, str]:
    """(heading, what to do) when the database, a file called ``name``, cannot be read.

    A damaged file (a power cut, a worn card) has many names: malformed, a disk
    error, text that cannot be decoded, a column that is not there. So the few
    problems that can pass by themselves are listed instead, and nobody is told
    to delete anything for them.
    """
    # The last eight bits say which kind of error it is, the others only the variety.
    code = getattr(problem, "sqlite_errorcode", 0)
    passes = code & 0xFF in _PASSES or (
        code & 0xFF == sqlite3.SQLITE_IOERR and code not in _UNREADABLE)
    if isinstance(problem, (sqlite3.Error, UnicodeError)) and not passes:
        return ("The database cannot be read.",
                f"Stop the engine, delete `{name}` in the data folder and start the engine "
                "again. Its stored readings are lost, nothing else.")
    return ("The database is busy or cannot be opened just now.",
            "No level is shown until it can be read. If this stays, check that the engine "
            "runs and that the disk is not full.")


def _count(value) -> int:
    """A stored count as an int, treating NULL, NaN and junk as zero.

    A risk row written before the mesh columns existed holds NULL, which pandas
    turns into NaN -- and ``nan or 0`` is ``nan``, because NaN is truthy, so the
    obvious guard does not fire and int(nan) takes the whole page down.
    """
    if value is None:
        return 0
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0
    return 0 if math.isnan(number) else int(number)


def score_text(score) -> str:
    """'79.8' -> '79/100'. Floored, never rounded.

    The engine floors a score before naming its band, so rounding it for
    display can print a number on the wrong side of the boundary the same page
    is showing: 79.8 shown as "80/100 · WARNING" reads as a contradiction of
    the dashboard's own CRITICAL-at-80 line.
    """
    try:
        return f"{math.floor(float(score))}/100"
    except (TypeError, ValueError):
        return "—/100"


def corroboration_line(corroboration: str, agreeing: int, neighbours: int) -> str:
    """One sentence on whether the mesh can vouch for a node's reading.

    Empty for a node that is not raised in the first place -- there is nothing
    to corroborate and nothing worth saying.
    """
    state = str(corroboration or "quiet")
    agreeing, neighbours = _count(agreeing), _count(neighbours)
    if state == "corroborated":
        return (f"**Confirmed by the mesh** — {agreeing} of this node's "
                f"{neighbours} neighbours within 6 km report the same hazard.")
    if state == "uncorroborated":
        return ("**No neighbour sees this.** None of this node's "
                f"{neighbours} neighbours within 6 km reports the same hazard, so "
                "the score is damped and the action is to check the equipment, "
                "not the hazard.")
    if state == "partial":
        return (f"**Partly corroborated** — {agreeing} of {neighbours} neighbours "
                "agree, which is not yet enough to escalate.")
    if state == "unavailable":
        if neighbours == 0:
            return ("**Cannot be corroborated** — no other node lies within 6 km, "
                    "so the mesh has no second opinion to offer here.")
        return (f"**Cannot be corroborated** — only {neighbours} other node"
                f"{'' if neighbours == 1 else 's'} "
                f"{'lies' if neighbours == 1 else 'lie'} within 6 km, so the mesh has "
                "no second opinion to offer here.")
    return ""


# What the first screen calls each kind of alert (backend/risk_engine.py, alert_type_for).
_HEADLINES = {"flood": "flood risk at {}", "heatwave": "dangerous heat at {}",
              "smog": "unhealthy air at {}", "storm": "storm risk at {}",
              "cold": "dangerous cold at {}", "sensor-check": "check the sensor at {}"}


def headline(alert_type: str, place: str) -> str:
    """The alert in a few words: ``flood risk at Regent's Canal``."""
    return _HEADLINES.get(str(alert_type), "high risk at {}").format(place)


def measured_line(rows: list[dict]) -> str:
    """What was measured and what was not, counted from the rows on the screen.

    What a silent sensor left behind is counted apart: it is not measured now.
    """
    kinds = (("hardware", "from a physical sensor"), ("api", "from the live weather feed"),
             ("archive", "recorded"))
    sources = [str(r.get("source")) for r in rows]
    states = [(str(r.get("source")), UNREAD.get(r.get("quality_flag"))) for r in rows]
    real = [(states.count((key, state)), f"{words} ({state})" if state else words)
            for key, words in kinds for state in (None, *UNREAD.values())
            if (key, state) in states]
    simulated = sum(s in ("demo", "simulation") for s in sources)
    unknown = len(sources) - simulated - sum(n for n, _ in real)
    if not real and not unknown:
        return (f"All {len(sources)} readings are simulated. None of them was measured."
                if sources else "No readings yet.")
    parts = real + [(simulated, "simulated"), (unknown, "of unknown origin")]
    listed = ", ".join(f"{n} {words}" for n, words in parts if n)
    return f"{len(sources)} readings: {listed}."
