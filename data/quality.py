"""Where a stored score or alert came from, how good that data was, and whether the file is whole.

The tables of scores and alerts do not keep the quality flag themselves
(``data/database.py`` is locked, see PRINCIPLES.md), so it is read back from the
readings: the last one of that node up to that moment.
"""
import sqlite3

from data.database import _get_conn


def check_database() -> None:
    """Raise ``sqlite3.DatabaseError`` if SQLite finds damage anywhere in the file.

    A page torn by a power cut does not always end in an error: rows can be gone,
    and with them a place that is under water. So the whole file is read, before
    every drawing of a page: under 0.1 s for half an hour of readings on a laptop.
    """
    found, = _get_conn().execute("PRAGMA integrity_check(1)").fetchone()
    if found != "ok":
        raise sqlite3.DatabaseError(found)


def origin_at(node_id: str, timestamp: str) -> dict:
    """{"source", "quality_flag"} of the node's last reading up to ``timestamp``."""
    row = _get_conn().execute(
        "SELECT source, quality_flag FROM sensor_readings "
        "WHERE node_id = ? AND timestamp <= ? ORDER BY timestamp DESC LIMIT 1",
        (node_id, timestamp)).fetchone()
    return dict(row) if row else {"source": None, "quality_flag": "missing"}
