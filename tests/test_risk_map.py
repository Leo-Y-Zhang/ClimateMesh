"""The Live Map: true to the mesh and to the engine, honest about gaps, readable in both themes.

The map is one SVG string, so these tests read the picture itself: which place
has the ring, whose links are strong, what stands inside a marker.
"""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from html import unescape
from itertools import combinations

import pytest

from backend.risk_engine import compute_all, calculate_base, risk_level
from config.nodes import NEIGHBOURS, NODES, NODES_BY_ID, haversine_km
from dashboard import risk_map as rm
from dashboard.accessibility import PALETTES, contrast_ratio
from dashboard.offline_map import BANDS, mesh_links
from sensors.simulated_adapter import SimulatedAdapter
from simulation.scenarios import SCENARIOS

ALL = [n["node_id"] for n in NODES]


def rows(score: float = 50.0, **every) -> list[dict]:
    return [{**n, "score": score, "level": risk_level(score), "source": "demo",
             "quality_flag": "ok", "dominant_hazard": "flood", **every} for n in NODES]


def scored(scenario: str, detector) -> list[dict]:
    """The rows as the page has them: each reading joined with the engine's risk."""
    readings = SimulatedAdapter(demo=True).read_all(scenario, 0.0)
    risks = {r["node_id"]: r for r in compute_all(readings, detector)}
    return [{**r, **risks[r["node_id"]]} for r in readings]


def drawing(picture: str) -> ET.Element:
    """The picture parsed as XML, so a tag that is not closed fails every test here."""
    return ET.fromstring(picture)


def place(picture: str, node_id: str) -> ET.Element:
    return next(g for g in drawing(picture).iter("g") if g.get("data-node") == node_id)


def words(element: ET.Element) -> list[str]:
    return [t.text for t in element.iter("text")]


def fill(element: ET.Element) -> str:
    return next(c.get("style") for c in element.iter("circle") if c.get("class") == "place")


def ringed(picture: str) -> list[str]:
    return [g.get("data-node") for g in drawing(picture).iter("g") if g.get("data-node")
            and any(c.get("class") == "ring" for c in g.iter("circle"))]


# --- where things are --------------------------------------------------------

def test_a_kilometre_is_as_long_in_every_direction():
    for a, b in combinations(NODES, 2):
        (x0, y0), (x1, y1) = (rm.project(n["longitude"], n["latitude"]) for n in (a, b))
        km = haversine_km(a["latitude"], a["longitude"], b["latitude"], b["longitude"])
        assert math.hypot(x1 - x0, y1 - y0) / rm.UNITS_PER_KM == pytest.approx(km, rel=0.01)


def label_boxes(picture: str, letter=8.6, tall=15) -> dict[str, tuple[float, float, float, float]]:
    """Where each name stands, with a generous width for its letters."""
    boxes = {}
    for node_id in ALL:
        text = next(t for t in place(picture, node_id).iter("text") if t.get("class") == "label")
        wide, x, y = len(text.text) * letter, float(text.get("x")), float(text.get("y"))
        left = {"start": x, "middle": x - wide / 2, "end": x - wide}[text.get("text-anchor")]
        boxes[node_id] = (left, y - tall, left + wide, y + 4)
    return boxes


@pytest.mark.parametrize("score", [0.0, 50.0, 100.0])
def test_no_name_leaves_the_picture_or_touches_another_name_or_marker(score):
    boxes = label_boxes(rm.risk_map(rows(score), focus="REGENTS-CANAL"))
    for node_id, (left, top, right, bottom) in boxes.items():
        assert 0 < left and right < rm.WIDTH and 0 < top and bottom < rm.HEIGHT, node_id
        for other in ALL:
            if other != node_id:
                n = NODES_BY_ID[other]
                x, y = rm.project(n["longitude"], n["latitude"])
                r = 7 + score * 0.12
                assert not (left - r < x < right + r and top - r < y < bottom + r), (node_id, other)
    for a, b in combinations(ALL, 2):
        (l0, t0, r0, b0), (l1, t1, r1, b1) = boxes[a], boxes[b]
        assert r0 <= l1 or r1 <= l0 or b0 <= t1 or b1 <= t0, (a, b)


def test_no_two_names_touch_in_the_larger_letters_of_a_small_screen():
    """The worst case is a storm: all twenty places are acting, so all twenty are named."""
    assert ".mesh-map .acting .label { font-size: 27px;" in rm.MAP_CSS
    boxes = label_boxes(rm.risk_map(rows(100.0), focus="BRIXTON"), letter=12.2, tall=20)
    touching = [(a, b) for a, b in combinations(ALL, 2)
                if not (boxes[a][2] <= boxes[b][0] or boxes[b][2] <= boxes[a][0]
                        or boxes[a][3] <= boxes[b][1] or boxes[b][3] <= boxes[a][1])]
    for name, (left, top, right, bottom) in boxes.items():
        for other in ALL:
            x, y = rm.project(NODES_BY_ID[other]["longitude"], NODES_BY_ID[other]["latitude"])
            if other != name and left - 19 < x < right + 19 and top - 19 < y < bottom + 19:
                touching.append((name, "marker of", other))
    assert touching == []


def test_the_links_drawn_are_exactly_the_engines_neighbours():
    links = mesh_links()
    assert len(links) == len(set(links))
    assert set(links) == {tuple(sorted((a, b))) for a, nbrs in NEIGHBOURS.items() for b in nbrs}
    # Ilford has one neighbour in range, so the mesh can never vouch for it in
    # either direction; the map has to show it hanging off a single link.
    assert sum("ILFORD" in link for link in links) == 1
    drawn = list(drawing(rm.risk_map(rows())).iter("line"))
    assert len(drawn) == len(links)
    ends = {frozenset(((float(e.get("x1")), float(e.get("y1"))),
                       (float(e.get("x2")), float(e.get("y2"))))) for e in drawn}
    assert ends == {frozenset(rm.project(NODES_BY_ID[n]["longitude"], NODES_BY_ID[n]["latitude"])
                              for n in link) for link in links}


# --- what it says about a place ------------------------------------------------

def test_a_marker_colour_is_its_band():
    for band, lo, hi, _colour in BANDS:
        assert risk_level(lo) == band
        assert risk_level(hi - 0.01) == band
        for palette in PALETTES.values():
            assert palette[band] in fill(place(rm.risk_map(rows(lo), palette), "ILFORD"))
    assert BANDS[0][1] == 0 and BANDS[-1][2] == 100


def test_every_place_is_drawn_once_with_its_name_and_the_source_of_its_reading():
    picture = drawing(rm.risk_map(rows()))
    assert sorted(g.get("data-node") for g in picture.iter("g") if g.get("data-node")) == sorted(ALL)
    names = [t.text for t in picture.iter("text") if t.get("class") == "label"]
    assert "Regent's Canal" in names and "REGENTS-CANAL" not in names
    cards = [words(g) for g in picture.iter("g") if g.get("class") == "tip"]
    assert len(cards) == len(NODES)
    assert all("source: Digital Twin (Demo)" in card and "data: ok" in card for card in cards)


def test_the_one_place_with_another_source_says_so_without_a_mouse():
    mixed = rows()
    mixed[3]["source"] = "hardware"
    picture = rm.risk_map(mixed)
    assert words(place(picture, mixed[3]["node_id"])) == ["River Wandle (Physical Sensor)"]
    assert words(place(picture, "ILFORD")) == ["Ilford"]


@pytest.mark.parametrize("quality", ["stale", "missing"])
def test_nobody_measured_it_is_a_question_mark_on_grey_and_never_calm(quality):
    unread = rows(2.0)
    unread[0]["quality_flag"] = quality
    picture = rm.risk_map(unread)
    here = place(picture, ALL[0])
    assert "?" in words(here) and rm.UNKNOWN in fill(here)
    assert "no good reading now" in picture
    card = next(words(g) for g in drawing(picture).iter("g")
                if g.get("class") == "tip" and "Thames Barrier" in words(g))
    assert "2/100 NO READING" in card and not any("SAFE" in line for line in card)


def test_a_place_that_is_not_in_the_rows_at_all_does_not_vanish_from_the_map():
    picture = rm.risk_map(rows(2.0)[:2])
    for node_id in ALL[2:]:
        here = place(picture, node_id)
        assert "?" in words(here) and rm.UNKNOWN in fill(here)
    assert picture.count("NO READING") == 18 and "no good reading now" in picture
    assert picture.count("source: Digital Twin (Demo)") == 2      # no source is claimed for the rest


def test_a_place_without_a_score_yet_is_a_question_mark_and_shows_no_nan():
    """The page joins readings and scores: a place that is not scored yet holds "not a number"."""
    page = rows(2.0)
    page[0].update(score=0.0, level="\u2014", dominant_hazard=float("nan"))
    picture = rm.risk_map(page)
    here = place(picture, ALL[0])
    assert "?" in words(here) and rm.UNKNOWN in fill(here)
    card = next(words(g) for g in drawing(picture).iter("g")
                if g.get("class") == "tip" and "Thames Barrier" in words(g))
    assert card[1:3] == ["no score yet", "main hazard: none"]
    assert "? no score yet" in picture and "nan" not in picture
    assert "no score yet" not in rm.risk_map(rows(2.0))


def test_a_high_place_that_went_quiet_keeps_its_level_and_says_that_it_is_old():
    unread = rows(90.0)
    unread[0]["quality_flag"] = "stale"
    picture = rm.risk_map(unread)
    here = place(picture, ALL[0])
    assert "?" in words(here) and PALETTES["standard"]["CRITICAL"] in fill(here)
    assert "90/100 CRITICAL (old data)" in picture


@pytest.mark.parametrize("score, drawn", [
    (None, 0), ("n/a", 0), (float("nan"), 0), (float("inf"), 0), (-5, 0), (1e9, 100)])
def test_a_score_that_is_no_number_or_out_of_range_never_breaks_the_picture(score, drawn):
    odd = rows()
    odd[0]["score"] = score
    assert f">{drawn}/100 MODERATE<" in rm.risk_map(odd)


def test_text_from_a_reading_cannot_become_markup():
    evil = '"><img src=x onerror=alert(1)><script>'
    picture = rm.risk_map(rows(dominant_hazard=evil, source=evil, level=evil), summary=evil)
    tags = {e.tag for e in drawing(picture).iter()}
    assert not tags & {"img", "script"}
    assert evil in unescape(picture)


def test_the_picture_asks_nobody_for_anything():
    picture = rm.risk_map(rows()) + rm.MAP_CSS
    assert not re.search(r"https?:|url\(|@import|<image|<use|href", picture)


def test_a_score_just_below_a_band_is_not_rounded_into_it():
    """79.6 is a WARNING; "80, WARNING" next to a key that says "Critical 80 to 100" is wrong."""
    picture = rm.risk_map(rows(79.6))
    assert "79" in words(place(picture, "ILFORD")) and ">79/100 WARNING<" in picture
    assert ">80<" not in picture and ">80/100" not in picture


# --- what it says about the mesh ---------------------------------------------------

@pytest.mark.parametrize("scenario", SCENARIOS)
def test_the_strong_links_go_to_the_neighbours_the_engine_counted(scenario, detector):
    page = scored(scenario, detector)
    by_id = {r["node_id"]: r for r in page}
    base = {r["node_id"]: calculate_base(r, detector) for r in page}
    raised = [r for r in page if r["corroboration"] in ("corroborated", "partial")]
    if scenario in ("flood", "heatwave", "smog", "storm"):
        assert raised, "nothing to see in this scenario: the test proves nothing"
    for row in raised:
        me = row["node_id"]
        counted = [n for n in NEIGHBOURS[me]
                   if base[n]["dominant_hazard"] == base[me]["dominant_hazard"]
                   and (base[n]["base_score"] >= 30 or base[n]["is_anomaly"])]
        assert len(counted) == row["correlated_count"]
        shown = rm.agreeing_neighbours(me, by_id)
        assert shown in (counted, []), me            # the right ones, or none at all
        strong = rm.risk_map(page, focus=me).count('class="link agrees"')
        assert strong == len(shown)


def test_the_flood_picture_shows_the_three_witnesses_of_the_worst_place(detector):
    page = scored("flood", detector)
    picture = rm.risk_map(page, focus="REGENTS-CANAL")
    assert ringed(picture) == ["REGENTS-CANAL"]
    assert rm.agreeing_neighbours("REGENTS-CANAL", {r["node_id"]: r for r in page}) == [
        n for n in NEIGHBOURS["REGENTS-CANAL"] if n in ("CAMDEN", "HAMPSTEAD", "HYDE-PARK")]
    assert "neighbours that see the same" in picture


def test_a_neighbour_with_another_hazard_is_no_witness():
    page = {r["node_id"]: r for r in rows(5.0)}
    me, (agrees, other) = "REGENTS-CANAL", NEIGHBOURS["REGENTS-CANAL"][:2]
    page[me].update(score=90.0, correlated_count=1)
    page[agrees].update(score=50.0)
    page[other].update(score=50.0, dominant_hazard="smog")
    assert rm.agreeing_neighbours(me, page) == [agrees]


def test_no_witness_is_drawn_when_the_engine_counted_another_number(detector):
    page = scored("flood", detector)
    for row in page:
        row["correlated_count"] = 1                # not what the rows add up to
    picture = rm.risk_map(page, focus="REGENTS-CANAL")
    assert "agrees" not in picture and "see the same" not in picture


def test_a_quiet_picture_has_no_ring_and_no_strong_link(detector):
    picture = rm.risk_map(scored("normal", detector))
    assert ringed(picture) == [] and "agrees" not in picture


# --- both themes ---------------------------------------------------------------------

def theme_colours() -> dict[str, tuple[str, str]]:
    pairs = re.findall(r"--map-([a-z-]+): light-dark\((#\w{6}), (#\w{6})\)", rm.MAP_CSS)
    plain = dict(re.findall(r"--map-([a-z-]+): (#\w{6});", rm.MAP_CSS))
    assert {name: light for name, light, _ in pairs} == plain      # the fallback is the light one
    return {name: (light, dark) for name, light, dark in pairs}


def test_every_word_on_the_map_can_be_read_in_both_themes():
    colours = theme_colours()
    for ink, ground in (("ink", "land"), ("soft", "land"), ("soft", "around"),
                        ("water-ink", "land"), ("tip-ink", "tip")):
        for theme in (0, 1):
            ratio = contrast_ratio(colours[ink][theme], colours[ground][theme])
            assert ratio >= 4.5, (ink, ground, ("light", "dark")[theme], round(ratio, 2))
