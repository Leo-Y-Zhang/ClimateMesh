"""The Live Map: twenty places, their risk, and the links that let them vouch for each other.

One SVG string, drawn here from the rows the page already has. It asks nobody
for anything (no map tiles, no script, no font), it cannot drift out of its
frame when the window is resized, and it is plain text, so the tests read the
picture itself. The colours live in the page's style sheet (``MAP_CSS``), so
the same picture follows the light and the dark theme.

Three things a reader must be able to see without being told: which place the
message is about (the ring), who agrees with it (the strong links), and which
places nobody has measured (a question mark on grey, never a calm green).

The outline of London and its rivers comes from ``basemap.json``, made by
``scripts/build_basemap.py`` from open official data.
"""

from __future__ import annotations

import json
import math
from html import escape
from pathlib import Path

from config.nodes import NEIGHBOUR_RADIUS_KM, NEIGHBOURS, NODES_BY_ID
from dashboard.accessibility import PALETTES, text_on
from dashboard.badges import quality_label, source_label
from dashboard.formatting import (
    NO_READING, UNREAD, node_name, score_text, shown_band,
)
from dashboard.offline_map import BANDS, mesh_links

BASEMAP = json.loads((Path(__file__).parent / "basemap.json").read_text(encoding="utf-8"))

LON_WINDOW, LAT_WINDOW = BASEMAP["window"]["lon"], BASEMAP["window"]["lat"]
WIDTH = 1000.0
_KM_PER_DEG_LON = 111.32 * math.cos(math.radians(51.5))
UNITS_PER_KM = WIDTH / ((LON_WINDOW[1] - LON_WINDOW[0]) * _KM_PER_DEG_LON)
HEIGHT = round((LAT_WINDOW[1] - LAT_WINDOW[0]) * 111.32 * UNITS_PER_KM, 1)

UNKNOWN = "#697580"           # a place without a good reading
ACTING = ("WARNING", "CRITICAL")

# Which side of its marker a name goes on, so that close places never write over each other.
LABEL_SIDE = {
    "HYDE-PARK": "left", "CENTRAL-LDN": "above", "REGENTS-CANAL": "left", "CAMDEN": "above",
    "CANARY-WHARF": "left", "GREENWICH": "left", "STRATFORD": "right",
    "VICTORIA-PARK": "left", "RIVER-LEA": "right", "WALTHAMSTOW": "right",
    "THAMES-BARRIER": "above", "ILFORD": "above", "LEWISHAM": "below", "DULWICH": "below",
    "BRIXTON": "right", "PUTNEY": "left", "RIVER-WANDLE": "below", "WIMBLEDON": "below",
    "RICHMOND-PARK": "below", "HAMPSTEAD": "left",
}
# Where each waterway's name sits: longitude, latitude, turn in degrees.
WATER_NAMES = {
    "River Thames": (0.088, 51.5135, 0), "River Lea": (-0.0520, 51.6010, 74),
    "River Wandle": (-0.1735, 51.4270, 82), "Regent's Canal": (-0.0930, 51.5265, 0),
}

# The page adds this to its style sheet. ``--map-*`` first in the light theme, then
# again for browsers that can follow the theme Streamlit sets on the page.
MAP_CSS = """
    .mesh-map { container-type: inline-size; margin: 0 0 0.5rem;
        --map-around: #eceff1; --map-land: #fafbfb; --map-border: #dde3e6; --map-water: #a5c9dd;
        --map-water-ink: #47718c; --map-ink: #263442; --map-soft: #536271; --map-link: #b4bfc8;
        --map-edge: #ffffff; --map-tip: #263442; --map-tip-ink: #ffffff; }
    @supports (color: light-dark(#000000, #ffffff)) { .mesh-map {
        --map-around: light-dark(#eceff1, #14191e); --map-land: light-dark(#fafbfb, #1f272e);
        --map-border: light-dark(#dde3e6, #2f3a43); --map-water: light-dark(#a5c9dd, #35607b);
        --map-water-ink: light-dark(#47718c, #8fb9d3); --map-ink: light-dark(#263442, #edf1f4);
        --map-soft: light-dark(#536271, #aebac4); --map-link: light-dark(#b4bfc8, #55636f);
        --map-edge: light-dark(#ffffff, #0e1317); --map-tip: light-dark(#263442, #edf1f4);
        --map-tip-ink: light-dark(#ffffff, #1b242c); } }
    .mesh-map svg { display: block; width: 100%; height: auto; border-radius: 6px; }
    .mesh-map text { font-family: "Source Sans Pro", "Source Sans 3", sans-serif;
        fill: var(--map-ink); }
    .mesh-map .around { fill: var(--map-around); }
    .mesh-map .land { fill: var(--map-land); stroke: var(--map-border); stroke-width: 1.2; }
    .mesh-map .water { fill: none; stroke: var(--map-water); stroke-linecap: round;
        stroke-linejoin: round; }
    .mesh-map .water-name { font-size: 15px; font-style: italic; fill: var(--map-water-ink);
        text-anchor: middle; }
    .mesh-map .link { stroke: var(--map-link); stroke-width: 1.4; }
    .mesh-map .link.agrees { stroke-width: 5; stroke-linecap: round; }
    .mesh-map .place { stroke: var(--map-edge); stroke-width: 2.5; }
    .mesh-map .ring { fill: none; stroke-width: 3.5; }
    .mesh-map .label { font-size: 17px; fill: var(--map-soft); paint-order: stroke;
        stroke: var(--map-land); stroke-width: 5px; stroke-linejoin: round; }
    .mesh-map .acting .label { font-size: 19px; font-weight: 600; fill: var(--map-ink); }
    .mesh-map .number { font-size: 17px; font-weight: 600; text-anchor: middle; }
    .mesh-map .spot { fill: transparent; }
    .mesh-map .tip { opacity: 0; pointer-events: none; transition: opacity 120ms; }
    .mesh-map .hover:hover .tip { opacity: 1; }
    .mesh-map .tip rect { fill: var(--map-tip); }
    .mesh-map .tip text { font-size: 17px; fill: var(--map-tip-ink); }
    .mesh-map .tip .strong { font-weight: 600; }
    .mesh-map .furniture { stroke: var(--map-soft); stroke-width: 1.6; fill: none; }
    .mesh-map .small { font-size: 15px; fill: var(--map-soft); }
    .mesh-map figcaption { color: var(--map-ink); display: flex; flex-wrap: wrap; gap: 0.15rem 1.1rem;
        padding-top: 0.55rem; font-size: 0.85rem; line-height: 1.5; }
    .mesh-map figcaption > span { display: inline-flex; align-items: center; gap: 0.4rem; }
    .mesh-map .key { display: inline-block; width: 0.7rem; height: 0.7rem; border-radius: 50%; }
    .mesh-map .key-line { display: inline-block; width: 1.4rem; height: 0;
        border-top: 1.5px solid var(--map-link); }
    .mesh-map .key-line.agrees { border-top-width: 4px; }
    @container (max-width: 560px) {
        .mesh-map .calm .label, .mesh-map .raised .label, .mesh-map .acting .number,
        .mesh-map .water-name { display: none; }
        .mesh-map .acting .label { font-size: 27px; stroke-width: 8px; }
        .mesh-map .small { font-size: 23px; } }
    @media (prefers-reduced-motion: reduce) { .mesh-map .tip { transition: none; } }
"""


def project(lon: float, lat: float) -> tuple[float, float]:
    """A place on the picture. A kilometre is as long north-south as east-west."""
    return (round((lon - LON_WINDOW[0]) * _KM_PER_DEG_LON * UNITS_PER_KM, 1),
            round((LAT_WINDOW[1] - lat) * 111.32 * UNITS_PER_KM, 1))


def _path(points: list, close: bool = False) -> str:
    return "M" + "L".join(f"{x:g} {y:g}" for x, y in (project(*p) for p in points)) \
        + ("Z" if close else "")


def _score(value) -> float:
    """0 to 100; anything that is not a number is 0, like everywhere on the page."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return min(100.0, max(0.0, number)) if math.isfinite(number) else 0.0


def agreeing_neighbours(node_id: str, rows: dict[str, dict]) -> list[str]:
    """The neighbours that see the same hazard, or none when that cannot be told.

    The engine stores how many agree, not which. They are worked out again here
    from what it did store (same main hazard, and raised before the neighbours
    and the AI were counted), and shown only if the number is the engine's own:
    a picture must not name a witness the engine did not count.
    """
    me = rows.get(node_id, {})
    agree = []
    for other in NEIGHBOURS.get(node_id, []):
        row = rows.get(other, {})
        if not row or row.get("dominant_hazard") != me.get("dominant_hazard"):
            continue
        lift = _score(row.get("ai_multiplier")) * _score(row.get("mesh_multiplier")) or 1.0
        if _score(row.get("score")) / lift >= BANDS[1][1] or _score(row.get("score")) >= BANDS[2][1]:
            agree.append(other)
    try:
        counted = int(me.get("correlated_count") or 0)
    except (TypeError, ValueError):
        counted = 0
    return agree if len(agree) == counted else []


def _label(node_id: str, x: float, y: float, radius: float, extra: str) -> str:
    side = LABEL_SIDE.get(node_id, "above")
    dx, dy, anchor = {"left": (-radius - 7, 6, "end"), "right": (radius + 7, 6, "start"),
                      "above": (0, -radius - 8, "middle"),
                      "below": (0, radius + 20, "middle")}[side]
    return (f'<text class="label" x="{x + dx:g}" y="{y + dy:g}" text-anchor="{anchor}">'
            f'{escape(node_name(node_id))}{extra}</text>')


def _tip(row: dict, x: float, y: float, radius: float) -> str:
    """The card a mouse gets: score, band, hazard, and where the number comes from."""
    lines = [node_name(row["node_id"]),
             "no score yet" if row["unscored"] else
             f"{score_text(_score(row.get('score')))} {row['shown']}",
             f"main hazard: {'none' if row['unscored'] else row.get('dominant_hazard') or 'none'}",
             f"source: {source_label(row.get('source'))}",
             f"data: {quality_label(row['quality'])}"]
    width = max(len(line) for line in lines) * 8.6 + 28
    height = len(lines) * 22 + 18
    left = min(max(8.0, x - width / 2), WIDTH - width - 8)
    top = y - radius - height - 12
    if top < 8:
        top = y + radius + 12
    text = "".join(
        f'<text class="{"strong" if i < 2 else "plain"}" x="{left + 14:g}" '
        f'y="{top + 27 + 22 * i:g}">{escape(str(line))}</text>' for i, line in enumerate(lines))
    return (f'<g class="hover"><circle class="spot" cx="{x:g}" cy="{y:g}" '
            f'r="{max(20.0, radius):g}"></circle><g class="tip"><rect x="{left:g}" y="{top:g}" '
            f'width="{width:g}" height="{height:g}" rx="5"></rect>{text}</g></g>')


def _basemap() -> str:
    """London once, for every picture: around, river, boroughs, and the small waterways."""
    rivers = {name: "".join(_path(line) for line in lines)
              for name, lines in BASEMAP["waterways"].items()}
    land = "".join(_path(ring, close=True) for ring in BASEMAP["boroughs"])
    names = "".join(
        f'<text class="water-name" transform="translate({x:g} {y:g}) rotate({turn})">'
        f"{escape(name)}</text>"
        for name, (lon, lat, turn) in WATER_NAMES.items() for x, y in [project(lon, lat)])
    # The boroughs end at the high-water line, so a broad stroke under them is
    # the tidal river with its true banks; above the tide a line is enough.
    tide = "".join(_path(line) for line in BASEMAP["tide"])
    return (f'<rect class="around" width="{WIDTH:g}" height="{HEIGHT:g}"></rect>'
            f'<path class="water" stroke-width="{1.1 * UNITS_PER_KM:.0f}" '
            f'd="{tide}"></path>'
            f'<path class="land" d="{land}"></path>'
            + "".join(f'<path class="water" stroke-width="{6 if name == "River Thames" else 4}" '
                      f'd="{d}"></path>' for name, d in rivers.items()) + names)


_BASE = _basemap()


def _furniture() -> str:
    """A 5 km scale bar and which way is north."""
    x1, y = WIDTH - 24, HEIGHT - 22
    x0 = x1 - 5 * UNITS_PER_KM
    return (f'<path class="furniture" d="M{x0:g} {y - 5:g}v10M{x0:g} {y:g}H{x1:g}'
            f'M{x1:g} {y - 5:g}v10"></path>'
            f'<text class="small" x="{(x0 + x1) / 2:g}" y="{y - 9:g}" text-anchor="middle">'
            '5 km, north is up</text>')


def risk_map(rows: list[dict], colours: dict[str, str] | None = None,
             focus: str | None = None, summary: str = "") -> str:
    """The map as one ``<figure>``, ready for ``st.markdown(unsafe_allow_html=True)``.

    ``rows`` are the page's merged rows (reading and risk of each place).
    ``focus`` is the place the message beside the map is about: it gets the ring,
    and the neighbours that agree with it get the strong links. ``summary`` is
    what a screen reader says instead of the picture.
    """
    colours = colours or PALETTES["standard"]
    places = []
    for row in rows:
        if row.get("node_id") not in NODES_BY_ID:
            continue
        quality = str(row.get("quality_flag") or "ok")
        level = str(row.get("level") or "")
        places.append(dict(row, quality=quality, shown=shown_band(level, quality), level=level,
                           unscored=level not in colours))
    by_id = {p["node_id"]: p for p in places}
    sources = [p.get("source") for p in places]
    usual = max(set(sources), key=sources.count) if sources else None
    # A place with no row at all is a place without a reading, not a place that is gone.
    places += [{"node_id": n, "quality": "missing", "level": "SAFE", "source": None,
                "shown": NO_READING, "unscored": False} for n in NODES_BY_ID if n not in by_id]

    agreeing = agreeing_neighbours(focus, by_id) if focus in by_id else []
    strong = {tuple(sorted((focus, other))) for other in agreeing}
    tone = colours.get(by_id[focus]["level"], UNKNOWN) if focus in by_id else UNKNOWN

    links, marks, tips = [], [], []
    for pair in sorted(mesh_links(), key=lambda p: p in strong):
        (x0, y0), (x1, y1) = (project(NODES_BY_ID[n]["longitude"], NODES_BY_ID[n]["latitude"])
                              for n in pair)
        look = (f'class="link agrees" style="stroke:{tone}"' if pair in strong
                else 'class="link"')
        links.append(f'<line {look} x1="{x0:g}" y1="{y0:g}" x2="{x1:g}" y2="{y1:g}"></line>')

    for place in sorted(places, key=lambda p: (_score(p.get("score")), p["node_id"])):
        node, node_id = NODES_BY_ID[place["node_id"]], place["node_id"]
        x, y = project(node["longitude"], node["latitude"])
        score = _score(place.get("score"))
        unread = place["quality"] in UNREAD or place["unscored"]
        acting = place["level"] in ACTING
        radius = max(7 + score * 0.12, 13 if unread else 0)
        fill = colours.get(place["level"], UNKNOWN)
        if unread and not acting and place["level"] != "MODERATE":
            fill = UNKNOWN                       # nobody measured it: not a calm colour
        mark = (f'<circle class="place" cx="{x:g}" cy="{y:g}" r="{radius:g}" '
                f'style="fill:{fill}"></circle>')
        if node_id == focus:
            mark = (f'<circle class="ring" cx="{x:g}" cy="{y:g}" r="{radius + 7:g}" '
                    f'style="stroke:{fill}"></circle>') + mark
        inside = "?" if unread else score_text(score).split("/")[0] if acting else ""
        if inside:
            mark += (f'<text class="number" x="{x:g}" y="{y + 6:g}" '
                     f'style="fill:{text_on(fill)}">{inside}</text>')
        # A place whose numbers come from somewhere else than most says so on the map.
        extra = ("" if place.get("source") in (usual, None) else
                 f" ({escape(source_label(place.get('source')))})")
        marks.append(f'<g class="{"acting" if acting else "raised" if score >= 30 else "calm"}" '
                     f'data-node="{escape(node_id)}">{mark}'
                     f"{_label(node_id, x, y, radius + (7 if node_id == focus else 0), extra)}</g>")
        tips.append(_tip(place, x, y, radius))

    key = "".join(f'<span><i class="key" style="background:{colours[band]}"></i>'
                  f"{band.title()} {lo} to {hi}</span>" for band, lo, hi, _ in BANDS)
    if any(p["quality"] in UNREAD for p in places):
        key += f'<span><i class="key" style="background:{UNKNOWN}"></i>? no good reading now</span>'
    if any(p["unscored"] for p in places):
        key += f'<span><i class="key" style="background:{UNKNOWN}"></i>? no score yet</span>'
    key += (f'<span><i class="key-line"></i>neighbours within {NEIGHBOUR_RADIUS_KM:g} km</span>')
    if strong:
        key += (f'<span><i class="key-line agrees" style="border-color:{tone}"></i>'
                "neighbours that see the same</span>")
    return (f'<figure class="mesh-map"><svg viewBox="0 0 {WIDTH:g} {HEIGHT:g}" role="img" '
            f'aria-label="{escape(summary or "Map of the risk at each place")}">{_BASE}'
            f'{"".join(links)}{"".join(marks)}{_furniture()}'
            f'{"".join(tips)}</svg><figcaption>{key}</figcaption></figure>')
