"""Rebuild ``dashboard/basemap.json``, the Live Map's outline of London and its rivers.

Nobody needs this to run Climate Mesh: the result is committed. It is here so
that the shapes can be checked against their sources, both published under the
Open Government Licence v3.0:

- borough boundaries: Office for National Statistics, "Local Authority Districts
  (December 2025) Boundaries UK BGC". They are clipped to the high-water line, so
  the tidal Thames is the gap between the boroughs;
- waterways: Ordnance Survey, "OS Open Rivers", as an ESRI shapefile.

    pip install pyproj       # only for this script: national grid to degrees
    python scripts/build_basemap.py --rivers oprvrs_essh_gb.zip

``--boroughs FILE`` reads a saved answer of the boundary service instead of asking it.
"""

from __future__ import annotations

import argparse
import json
import math
import struct
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# The part of London the map shows, close around the twenty places: (west, east), (south, north).
LON_WINDOW, LAT_WINDOW = (-0.335, 0.125), (51.398, 51.612)
OUT = ROOT / "dashboard" / "basemap.json"
RIVERS_PAGE = "https://osdatahub.os.uk/downloads/open/OpenRivers"
BOROUGHS_URL = ("https://services1.arcgis.com/ESMARspQHYMw9BZ9/arcgis/rest/services/"
                "Local_Authority_Districts_DEC_2025_Boundaries_UK_BGC/FeatureServer/0/query")
# Name in the data -> name on the map. OS calls the Regent's Canal by the name of
# the canal it is a part of, so what is drawn is the Grand Union Canal in the window.
NAMES = {"River Thames": "River Thames", "River Lea": "River Lea",
         "River Wandle": "River Wandle", "Regent's Canal": "Regent's Canal",
         "Grand Union Canal": "Regent's Canal"}
TOLERANCE_KM = 0.03          # about one pixel of the map
MARGIN = 0.02                # degrees kept outside the window, so no cut edge shows


def _km(point: tuple[float, float]) -> tuple[float, float]:
    return point[0] * 111.32 * math.cos(math.radians(51.5)), point[1] * 111.32


def simplify(points: list) -> list:
    """Douglas-Peucker: drop every point that is within the tolerance of the line."""
    if len(points) < 3:
        return points
    (ax, ay), (bx, by) = _km(points[0]), _km(points[-1])
    length = math.hypot(bx - ax, by - ay)
    worst, at = 0.0, 0
    for i in range(1, len(points) - 1):
        px, py = _km(points[i])
        off = (abs((bx - ax) * (ay - py) - (ax - px) * (by - ay)) / length if length
               else math.hypot(px - ax, py - ay))
        if off > worst:
            worst, at = off, i
    if worst <= TOLERANCE_KM:
        return [points[0], points[-1]]
    return simplify(points[:at + 1])[:-1] + simplify(points[at:])


def near_window(points: list) -> bool:
    lons, lats = [p[0] for p in points], [p[1] for p in points]
    return (max(lons) > LON_WINDOW[0] - MARGIN and min(lons) < LON_WINDOW[1] + MARGIN
            and max(lats) > LAT_WINDOW[0] - MARGIN and min(lats) < LAT_WINDOW[1] + MARGIN)


def clipped(ring: list) -> list:
    """A borough cut to the window and its margin (Sutherland-Hodgman, edge by edge)."""
    for axis, limit, sign in ((0, LON_WINDOW[0] - MARGIN, 1), (0, LON_WINDOW[1] + MARGIN, -1),
                              (1, LAT_WINDOW[0] - MARGIN, 1), (1, LAT_WINDOW[1] + MARGIN, -1)):
        kept = []
        for a, b in zip(ring, ring[1:] + ring[:1]):
            a_in, b_in = sign * (a[axis] - limit) >= 0, sign * (b[axis] - limit) >= 0
            if a_in:
                kept.append(a)
            if a_in != b_in:
                t = (limit - a[axis]) / (b[axis] - a[axis])
                kept.append((a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])))
        ring = kept
    return ring


def boroughs(saved: Path | None) -> list:
    if saved:
        data = json.loads(saved.read_text(encoding="utf-8"))
    else:
        query = urllib.parse.urlencode({
            "where": "LAD25CD LIKE 'E09%'", "outFields": "LAD25CD", "outSR": 4326,
            "geometryPrecision": 5, "f": "geojson"})
        with urllib.request.urlopen(f"{BOROUGHS_URL}?{query}", timeout=60) as answer:
            data = json.load(answer)
    if len(data["features"]) != 33:
        raise SystemExit(f"33 London boroughs expected, got {len(data['features'])}")
    rings = []
    for feature in sorted(data["features"], key=lambda f: f["properties"]["LAD25CD"]):
        shape = feature["geometry"]
        parts = (shape["coordinates"] if shape["type"] == "MultiPolygon"
                 else [shape["coordinates"]])
        for part in parts:
            ring, half = part[0], len(part[0]) // 2      # a ring ends where it starts,
            ring = simplify(ring[:half + 1])[:-1] + simplify(ring[half:])   # so: two halves
            ring = clipped(ring)
            if len(ring) > 3:
                rings.append(ring)
    return rings


def waterway_links(archive: Path) -> dict[str, list]:
    """The pieces of the waterways near the window, in degrees: "tide" and the named ones."""
    from pyproj import Transformer
    to_degrees = Transformer.from_crs(27700, 4326, always_xy=True).transform
    found: dict[str, list] = {}
    with zipfile.ZipFile(archive) as z:
        member = {Path(n).name: n for n in z.namelist()}
        with z.open(member["WatercourseLink.shp"]) as shp, \
                z.open(member["WatercourseLink.dbf"]) as dbf:
            shp.read(100)
            count, header, width = struct.unpack("<IHH", dbf.read(32)[4:12])
            fields = dbf.read(header - 32)
            column, at = {}, 1                # name -> where it is in a row (byte 0: deleted?)
            for i in range(0, len(fields) - 31, 32):
                column[fields[i:i + 11].split(b"\0")[0]] = slice(at, at + fields[i + 16])
                at += fields[i + 16]
            for _ in range(count):
                row = dbf.read(width)
                name = NAMES.get(row[column[b"name1"]].decode("latin1").strip())
                if row[column[b"form"]].strip() == b"tidalRiver":
                    name = "tide"             # whatever the reach is called there
                body = shp.read(struct.unpack(">I", shp.read(8)[4:])[0] * 2)
                if not name:
                    continue
                parts, total = struct.unpack("<2i", body[36:44])
                assert parts == 1, "one line for each piece is expected"
                flat = struct.unpack(f"<{2 * total}d", body[48:48 + 16 * total])
                line = [to_degrees(x, y) for x, y in zip(flat[::2], flat[1::2])]
                if near_window(line):
                    found.setdefault(name, []).append(line)
    return found


def joined(parts: list) -> list:
    """Pieces that touch, end to end, as one line each."""
    parts, lines = list(parts), []
    while parts:
        line, grew = parts.pop(0), True
        while grew:
            grew = False
            for i, piece in enumerate(parts):
                for p in (piece, piece[::-1]):
                    if math.dist(line[-1], p[0]) < 1e-6:
                        line, grew = line + p[1:], True
                    elif math.dist(line[0], p[-1]) < 1e-6:
                        line, grew = p[:-1] + line, True
                    if grew:
                        break
                if grew:
                    del parts[i]
                    break
        lines.append(line)
    return lines


def short(line: list) -> list:
    return [[round(lon, 4), round(lat, 4)] for lon, lat in line]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--rivers", type=Path, required=True, help=f"zip from {RIVERS_PAGE}")
    parser.add_argument("--boroughs", type=Path, help="saved GeoJSON of the boundary service")
    args = parser.parse_args()
    water = {name: [short(simplify(line)) for line in joined(parts)]
             for name, parts in sorted(waterway_links(args.rivers).items())}
    result = {
        "credit": "Contains OS data and National Statistics data "
                  "© Crown copyright and database right 2026",
        "licence": "Open Government Licence v3.0",
        "sources": [BOROUGHS_URL, RIVERS_PAGE],
        "window": {"lon": LON_WINDOW, "lat": LAT_WINDOW},
        "boroughs": [short(ring) for ring in boroughs(args.boroughs)],
        "tide": water.pop("tide"),
        "waterways": water,
    }
    text = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
    OUT.write_bytes((text + "\n").encode("utf-8"))
    print(f"{OUT.name}: {OUT.stat().st_size / 1000:.0f} kB, "
          f"{len(result['boroughs'])} borough outlines, tide {len(result['tide'])} lines, "
          + ", ".join(f"{k} {len(v)} lines, {sum(map(len, v))} points"
                      for k, v in water.items()))


if __name__ == "__main__":
    main()
