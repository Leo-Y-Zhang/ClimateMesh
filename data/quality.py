"""Where a stored score or alert came from, and how good that data was.

The tables of scores and alerts do not keep the quality flag themselves
(``data/database.py`` is locked, see PRINCIPLES.md), so it is read back from the
readings: the last one of that node up to that moment.
"""
from data.database import _get_conn


def origin_at(node_id: str, timestamp: str) -> dict:
    """{"source", "quality_flag"} of the node's last reading up to ``timestamp``."""
    row = _get_conn().execute(
        "SELECT source, quality_flag FROM sensor_readings "
        "WHERE node_id = ? AND timestamp <= ? ORDER BY timestamp DESC LIMIT 1",
        (node_id, timestamp)).fetchone()
    return dict(row) if row else {"source": None, "quality_flag": "missing"}
