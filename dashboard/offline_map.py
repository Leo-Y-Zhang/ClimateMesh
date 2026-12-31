"""The geography shared by the pictures: bands, mesh links, and a sketch of the waterways.

The Live Map itself is drawn in :mod:`dashboard.risk_map`, on official outlines.
The hand-traced waterways and the wider window here belong to the replay
animations and figures (``scripts/replay_animation.py``, ``scripts/replay_figures.py``),
which are published results and keep the drawing they were made with.
"""

from __future__ import annotations

import math

from config.nodes import NEIGHBOURS

# Approximate courses of the main waterways, used only for orientation (traced
# by hand from bridge and lock positions, not surveyed). Each is a list of
# (latitude, longitude) points, upstream first.
WATERWAYS: dict[str, list[tuple[float, float]]] = {
    "River Thames": [
        (51.398, -0.435), (51.404, -0.405), (51.405, -0.372),
        (51.403, -0.343), (51.411, -0.311), (51.431, -0.322), (51.446, -0.323),
        (51.457, -0.308), (51.464, -0.316), (51.471, -0.320), (51.480, -0.305),
        (51.488, -0.287), (51.473, -0.270), (51.472, -0.252), (51.483, -0.240),
        (51.488, -0.230), (51.478, -0.220), (51.467, -0.213), (51.465, -0.188),
        (51.482, -0.172), (51.485, -0.150), (51.488, -0.127), (51.501, -0.122),
        (51.509, -0.115), (51.510, -0.104), (51.508, -0.088), (51.505, -0.075),
        (51.504, -0.060), (51.508, -0.040), (51.500, -0.029), (51.489, -0.021),
        (51.484, -0.009), (51.493, 0.002), (51.505, 0.004), (51.507, 0.009),
        (51.497, 0.015), (51.497, 0.037), (51.495, 0.068), (51.505, 0.087),
        (51.506, 0.115), (51.506, 0.140), (51.483, 0.180), (51.470, 0.205),
        (51.462, 0.245),
    ],
    "River Lea": [
        (51.612, -0.045), (51.585, -0.037), (51.560, -0.027), (51.545, -0.015),
        (51.530, -0.010), (51.517, -0.004), (51.508, 0.006),
    ],
    "River Wandle": [
        (51.462, -0.193), (51.452, -0.190), (51.440, -0.188), (51.425, -0.185),
        (51.412, -0.182), (51.398, -0.170),
    ],
    "Regent's Canal": [
        (51.523, -0.184), (51.531, -0.163), (51.541, -0.146), (51.536, -0.123),
        (51.533, -0.104), (51.536, -0.075), (51.535, -0.050), (51.524, -0.040),
        (51.511, -0.036),
    ],
}

# Where each waterway's name sits (latitude, longitude, x-anchor), chosen to
# stay clear of the node labels and of the node that shares its name.
WATERWAY_LABEL_AT: dict[str, tuple[float, float, str]] = {
    "River Thames": (51.497, -0.287, "center"),
    "River Lea": (51.612, -0.042, "left"),
    "River Wandle": (51.398, -0.166, "left"),
    "Regent's Canal": (51.5225, -0.093, "center"),
}

# Which side of its marker each node's name goes on. Nodes that sit close
# together get labels on different sides so the names never overlap.
LABEL_POS: dict[str, str] = {
    "HYDE-PARK": "bottom center", "CENTRAL-LDN": "top right",
    "REGENTS-CANAL": "top left", "CAMDEN": "top right",
    "CANARY-WHARF": "middle left", "GREENWICH": "bottom center",
    "STRATFORD": "middle right", "VICTORIA-PARK": "top center",
    "RIVER-LEA": "middle right", "WALTHAMSTOW": "middle right",
    "THAMES-BARRIER": "top right", "ILFORD": "top center",
    "LEWISHAM": "bottom center", "DULWICH": "bottom center",
    "BRIXTON": "top center", "PUTNEY": "top left",
    "RIVER-WANDLE": "bottom right", "WIMBLEDON": "bottom center",
    "RICHMOND-PARK": "bottom center", "HAMPSTEAD": "top center",
}

# The window the replay pictures show: (south, north) latitude, (west, east) longitude.
LAT_RANGE = (51.392, 51.624)
LON_RANGE = (-0.432, 0.228)
_LAT0 = 51.5
# How many pixels a degree of latitude gets per pixel of a degree of longitude.
ASPECT = 1 / math.cos(math.radians(_LAT0))

# A marker's colour is its band, the same four colours the sidebar's dots use,
# so the map and the band word next to a score can never disagree.
BANDS = (("SAFE", 0, 30, "#2ecc71"), ("MODERATE", 30, 60, "#f1c40f"),
         ("WARNING", 60, 80, "#e67e22"), ("CRITICAL", 80, 100, "#e74c3c"))
BAND_COLOURS = {band: colour for band, _, _, colour in BANDS}


def mesh_links() -> list[tuple[str, str]]:
    """Every neighbour pair once, in a stable order: the mesh the engine uses."""
    return sorted({tuple(sorted((a, b))) for a, nbrs in NEIGHBOURS.items() for b in nbrs})
