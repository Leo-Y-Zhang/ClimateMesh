"""The leaf node guides must match the code they describe."""

from __future__ import annotations

import json
import re
from pathlib import Path

import run
from scripts import leaf_compare, leaf_depth_check
from scripts.leaf_wiring_diagram import gp_pins, physical
from tests.leaf_fakes import diary

ROOT = Path(__file__).resolve().parent.parent
GUIDE = (ROOT / "docs" / "leaf_node.md").read_text(encoding="utf-8")
DEMO = (ROOT / "docs" / "leaf_node_demo.md").read_text(encoding="utf-8")
README = (ROOT / "README.md").read_text(encoding="utf-8")
FIRST_READINGS = ROOT / "evidence" / "leaf-depth" / "2026-12-28"


def wiring_table() -> dict[str, tuple[int, str]]:
    rows = re.findall(r"^\| (Sensor \w+|Rain gauge wire \w) \| pin (\d+) \| (\S+) \|", GUIDE,
                      flags=re.MULTILINE)
    return {name: (int(pin), label) for name, pin, label in rows}


def test_the_wiring_table_matches_the_firmware_settings():
    pins = gp_pins()
    table = wiring_table()
    assert table["Sensor VCC"] == (36, "3V3(OUT)")
    assert table["Sensor Trig"] == (physical(pins["TRIG_PIN"]), f"GP{pins['TRIG_PIN']}")
    assert table["Sensor Echo"] == (physical(pins["ECHO_PIN"]), f"GP{pins['ECHO_PIN']}")
    assert table["Rain gauge wire A"] == (physical(pins["RAIN_PIN"]), f"GP{pins['RAIN_PIN']}")
    assert table["Sensor GND"][1] == table["Rain gauge wire B"][1] == "GND"
    assert len({pin for pin, _ in table.values()}) == 6       # one wire per pin


def test_the_guide_points_at_the_official_firmware_and_its_own_files():
    for url in ("https://micropython.org/download/RPI_PICO_W/",
                "https://micropython.org/download/RPI_PICO2_W/"):
        assert url in GUIDE
    assert "mpremote cp leaf_logic.py leaf_diary.py leaf_hw.py main.py config.py :" in GUIDE
    for name in ("leaf_logic.py", "leaf_diary.py", "leaf_hw.py", "main.py", "config.example.py"):
        assert (ROOT / "firmware" / "leaf_node" / name).exists()
    assert "](leaf_node_wiring.svg)" in GUIDE and (ROOT / "docs" / "leaf_node_wiring.svg").exists()


def test_the_ruler_check_is_described_and_cited():
    assert "## 8. Check the depth sensor against a ruler" in GUIDE
    assert "python scripts/leaf_depth_check.py" in GUIDE
    assert "Bond, S., Ogundipe, F., Naz, F., Brown, H. and Keevil, G. (2026)" in GUIDE
    assert "£315 to £607" in GUIDE and "about $200" in GUIDE and "9 May 2024" in GUIDE


def test_leaving_it_outside_is_told_as_it_is_programmed():
    section = GUIDE.split("## 9. Leave it outside for weeks\n", 1)[1].split("\n## ", 1)[0]
    words = " ".join(section.split())
    assert diary.EVERY_S == 300 and "every five minutes" in words
    lines_a_day = 86_400 // diary.EVERY_S
    assert f"{diary.LINES_PER_FILE / lines_a_day:.1f} days" == "3.6 days" and "3.6 days" in words
    for name in ("leaf_update.py", "leaf_collect.py", "leaf_compare.py"):
        assert f"python scripts/{name}" in section
    assert (f"{leaf_compare.ENOUGH_MM:g} mm" in words
            and f"{leaf_compare.ENOUGH_DAYS} rainy days" in words)
    assert "never copies" in words and "do not publish" in words.lower()


def test_the_first_readings_are_told_as_recorded():
    recorded = (FIRST_READINGS / "depth_check.json").read_text(encoding="utf-8")
    report = json.loads(recorded)
    rows, overall = leaf_depth_check.summarise(report["levels"])
    assert [level["n"] for level in report["levels"]] == [row["n"] for row in rows] == [8, 8, 8]
    table = (FIRST_READINGS / "depth_check.md").read_text(encoding="utf-8")
    assert table.startswith(leaf_depth_check.markdown(report, rows, overall))
    disturbed = report["left_out"][0]
    assert len(disturbed["readings_cm"]) == 8 and disturbed["reference_cm"] == 1.9
    spread = f"{min(disturbed['readings_cm'])} to {max(disturbed['readings_cm'])} cm"
    note = (FIRST_READINGS / "README.md").read_text(encoding="utf-8")
    means = "{:.2f}, {:.2f} and {:.2f} cm".format(*(row["mean_cm"] for row in rows))
    empty, *wet = (row["reference_cm"] for row in rows)
    assert empty == 0                               # an empty box is no depth of water
    depths = "empty and then with {:g} and {:g} cm of still water".format(*wet)
    for text in (GUIDE, README, note, table):       # never the result without its disturbed series
        assert spread in " ".join(text.split())
    for text in (GUIDE, README, note):
        words = " ".join(text.split())
        assert means in words and depths in words and "not an accuracy for a flood" in words
        assert "hree depths of" not in words and "3 depths of" not in words
    for text in (recorded, table, note):            # nothing of the network it was read on
        assert not re.search(r"\b(10|172|192)\.\d+\.\d+\.\d+\b|http://", text)


def test_every_command_the_guides_give_exists():
    modes = run.build_parser()._option_string_actions["--mode"].choices
    for text in (GUIDE, DEMO):
        for mode in re.findall(r"run\.py --mode ([\w-]+)", text):
            assert mode in modes, mode
        for script in re.findall(r"python (scripts/[\w_]+\.py)", text):
            assert (ROOT / script).exists(), script


def test_the_readme_links_both_guides():
    assert "](docs/leaf_node.md)" in README and "](docs/leaf_node_demo.md)" in README
