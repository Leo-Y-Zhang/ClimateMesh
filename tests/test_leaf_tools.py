"""The leaf node's helper scripts: the one-shot check, the ruler check and the wiring diagram."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from scripts import leaf_check, leaf_depth_check, leaf_wiring_diagram
from sensors import leaf_adapter
from sensors.leaf_adapter import LeafConfig, LeafError
from tests.leaf_fakes import StandInLeaf, answer_json, answer_raw, leaf_payload

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def pico():
    leaf = StandInLeaf()
    yield leaf
    leaf.close()


@pytest.fixture
def no_leaf_configured(tmp_path, monkeypatch):
    path = tmp_path / "sensor_config.json"
    path.write_text(json.dumps({"leaf_node": {"address": "", "node_id": "REGENTS-CANAL"}}))
    monkeypatch.setattr(leaf_adapter, "CONFIG_PATH", path)


def run_check(config):
    lines: list[str] = []
    code = leaf_check.check(config, out=lines.append)
    return code, "\n".join(lines)


# --- scripts/leaf_check.py -------------------------------------------------------

def test_the_check_reports_a_live_leaf(pico):
    pico.behaviours.append(answer_json(leaf_payload(depth=6.0, tips=4,
                                                    day=leaf_adapter.london_today())))
    code, text = run_check(LeafConfig(pico.address, "REGENTS-CANAL"))
    assert code == 0
    assert "RESULT: LEAF NODE LIVE" in text
    assert "6.0 cm (this site floods at 10 cm)" in text
    assert "source                 hardware" in text
    assert "quality_flag           estimated" in text


def test_the_check_explains_a_leaf_that_does_not_answer():
    code, text = run_check(LeafConfig("127.0.0.1:9", "REGENTS-CANAL", timeout_s=0.5))
    assert code == 1
    assert "RESULT: NO VALID ANSWER - could not reach the leaf" in text
    assert "http://127.0.0.1:9/reading" in text


def test_the_check_shows_why_an_answer_failed_the_checks(pico):
    pico.behaviours.append(answer_raw(b"HTTP/1.0 200 OK\r\nContent-Type: application/json\r\n\r\n"
                                      b'{"seq": 1}'))
    code, text = run_check(LeafConfig(pico.address, "REGENTS-CANAL"))
    assert code == 1
    assert "failed the hub's checks: missing field" in text


def test_the_check_refuses_an_old_measurement(pico):
    pico.behaviours.append(answer_json(leaf_payload(depth=6.0, age_s=40.0)))
    code, text = run_check(LeafConfig(pico.address, "REGENTS-CANAL"))
    assert code == 1
    assert "measured 40 s ago, more than the 15 s allowed" in text


def test_the_check_needs_an_address(no_leaf_configured, capsys):
    assert leaf_check.main([]) == 1
    assert "leaf_node.address" in capsys.readouterr().out
    assert leaf_check.main(["--address", "http://192.168.1.50/reading"]) == 1
    assert "must be an IP address" in capsys.readouterr().out


# --- scripts/leaf_depth_check.py ---------------------------------------------------

def test_the_statistics_per_level():
    rows, overall = leaf_depth_check.summarise([
        {"reference_cm": 4.0, "readings_cm": [4.1, 4.3, 3.9], "failed_attempts": 0},
        {"reference_cm": 8.0, "readings_cm": [7.8, 7.8], "failed_attempts": 2},
    ])
    first, second = rows
    assert first["n"] == 3
    assert first["mean_cm"] == pytest.approx(4.1)
    assert first["mean_error_cm"] == pytest.approx(0.1)
    assert first["sd_cm"] == pytest.approx(0.2)
    assert (first["error_min_cm"], first["error_max_cm"]) == (pytest.approx(-0.1), pytest.approx(0.3))
    assert second["mean_error_cm"] == pytest.approx(-0.2) and second["sd_cm"] == 0.0
    assert overall["n"] == 5
    assert overall["mean_error_cm"] == pytest.approx((0.1 + 0.3 - 0.1 - 0.2 - 0.2) / 5)


def test_a_level_with_no_readings_is_reported_not_divided_by_zero():
    rows, overall = leaf_depth_check.summarise(
        [{"reference_cm": 2.0, "readings_cm": [], "failed_attempts": 15}])
    assert rows[0]["mean_cm"] is None and rows[0]["sd_cm"] is None
    assert overall["n"] == 0 and overall["mean_error_cm"] is None


def test_collect_counts_each_measurement_once_and_retries_failures():
    answers = iter(["oops", "", "4.2"])
    script = [
        leaf_payload(depth=0.1, seq=10),
        leaf_payload(depth=0.1, seq=10),                     # served again: not counted twice
        LeafError("no complete answer within 2 s"),          # retried
        leaf_payload(depth=0.0, seq=11),
        leaf_payload(depth=4.0, seq=12),
        leaf_payload(depth=0.0, seq=13, distance_cm=None, depth_cm=None,
                     health={**leaf_payload()["health"], "distance": "no_echo"}),  # retried
        leaf_payload(depth=4.1, seq=14),
    ]

    def read():
        item = script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    said: list[str] = []
    levels = leaf_depth_check.collect([0, 4], 2, read, ask=lambda prompt: next(answers),
                                      say=said.append, pause=lambda s: None)
    assert levels[0]["reference_cm"] == 0.0 and levels[0]["readings_cm"] == [0.1, 0.0]
    assert levels[0]["seqs"] == [10, 11] and levels[0]["failed_attempts"] == 1
    assert levels[1]["reference_cm"] == 4.2          # typed: the ruler showed 4.2 cm
    assert levels[1]["readings_cm"] == [4.0, 4.1] and levels[1]["failed_attempts"] == 1
    assert any("not a number" in line for line in said)


def test_a_whole_bench_run_writes_the_table_json_and_figure(pico, tmp_path, no_leaf_configured):
    water = {"depth": 0.0, "seq": 0}

    def behaviour(conn):
        water["seq"] += 1
        wobble = (water["seq"] % 3 - 1) * 0.1          # -0.1, 0.0 or +0.1 cm
        answer_json(leaf_payload(depth=max(0.0, water["depth"] + wobble), seq=water["seq"]))(conn)

    pico.behaviours.append(behaviour)
    typed = iter(["", "4"])

    def ask(prompt):
        answer = next(typed)
        water["depth"] = float(answer or 0)
        return answer

    out = tmp_path / "result"
    said: list[str] = []
    code = leaf_depth_check.main(["--address", pico.address, "--levels", "0,4", "--readings", "3",
                                  "--out", str(out)], ask=ask, say=said.append,
                                 pause=lambda s: None)
    assert code == 0
    table = (out / "depth_check.md").read_text()
    assert "| Ruler depth (cm) | Readings | Mean sensor depth (cm) | Mean error (cm) |" in table
    assert re.search(r"\| 4\.0 \| 3 \| [0-9.]+ \| [+-][0-9.]+ \| [0-9.]+ \|", table)
    assert "Bond et al. (2026)" in table and "still water only" in table
    report = json.loads((out / "depth_check.json").read_text())
    assert [lvl["n"] for lvl in report["levels"]] == [3, 3]
    assert report["dry_distance_cm"] == 50.0 and report["address"] == pico.address
    assert abs(report["all_levels"]["mean_error_cm"]) <= 0.2
    assert (out / "depth_check.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    assert any("Mean error" in line for line in said)


def test_the_bench_run_needs_a_leaf(no_leaf_configured):
    said: list[str] = []
    assert leaf_depth_check.main([], say=said.append) == 1
    assert any("--address" in line for line in said)


# --- scripts/leaf_wiring_diagram.py ---------------------------------------------------

def test_the_committed_wiring_diagram_is_up_to_date():
    assert leaf_wiring_diagram.main(["--check"]) == 0


def test_the_diagram_draws_the_pins_the_firmware_uses():
    pins = leaf_wiring_diagram.gp_pins()
    drawing = (ROOT / "docs" / "leaf_node_wiring.svg").read_text()
    for key in ("TRIG_PIN", "ECHO_PIN", "RAIN_PIN"):
        physical = leaf_wiring_diagram.physical(pins[key])
        assert f"pin {physical} GP{pins[key]}" in drawing
    assert "pin 36 3V3(OUT)" in drawing
    assert (leaf_wiring_diagram.physical(27), leaf_wiring_diagram.physical(26),
            leaf_wiring_diagram.physical(21)) == (32, 31, 27)


def test_an_out_of_date_diagram_is_caught(tmp_path, monkeypatch):
    monkeypatch.setattr(leaf_wiring_diagram, "OUT", tmp_path / "wiring.svg")
    monkeypatch.setattr(leaf_wiring_diagram, "ROOT", tmp_path)
    assert leaf_wiring_diagram.main(["--check"]) == 1
    assert leaf_wiring_diagram.main([]) == 0
    assert leaf_wiring_diagram.main(["--check"]) == 0
