"""The diary's collector against the firmware's own diary, over real sockets."""

from __future__ import annotations

import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

import pytest

from scripts import leaf_collect
from tests.leaf_fakes import StandInLeaf, answer_raw, logic
from tests.leaf_fakes import diary as diary_module

MARK = 1_800_000_000                                  # 2027-01-15 08:00 UTC


class Node:
    """A stand-in Pico: the firmware's diary behind the firmware's HTTP answers."""

    def __init__(self, folder):
        self.flash = folder / "flash"
        self.flash.mkdir()
        self.new_id = "0a1b2c3d"
        self.start()
        self.leaf = StandInLeaf()
        self.leaf.behaviours.append(self.answer)
        self.cut_off = 0                              # this many answers end early

    def start(self, at=None):
        """Power on. ``at`` is the UTC time if the clock gets set."""
        self.diary = diary_module.Diary(f"{self.flash}/", self.new_id,
                                        space=lambda: (4096, 4096, 640, 600))
        self.on, self.uptime, self.tips = at, 0, 0

    def live(self, lines, tips=0):
        for _ in range(lines):
            self.uptime += 300
            self.tips += tips
            span = diary_module.Span()
            span.add(50.0, 0.0, "ok", 5, 5)
            utc = None if self.on is None else self.on + self.uptime
            assert self.diary.add(utc, self.uptime, self.tips, span)

    def answer(self, conn):
        request = self.leaf.requests[-1]
        size, parts = self.diary.answer(logic.log_start(request), {
            "uptime_s": self.uptime, "utc": self.on and self.on + self.uptime,
            "mm_per_tip": 0.2794})
        body = b"".join(parts)
        if self.cut_off:
            self.cut_off -= 1
            body = body[:-100]
        conn.sendall(logic.http_head(200, "text/plain", size) + body)


@pytest.fixture
def node(tmp_path):
    node = Node(tmp_path)
    yield node
    node.leaf.close()


@pytest.fixture
def run(node, tmp_path, capsys):
    """Run the collector as the command line does; returns (exit code, what it said)."""
    def go(*more):
        code = leaf_collect.main(["--folder", str(tmp_path / "private"), "--address",
                                  node.leaf.address, *more])
        return code, capsys.readouterr().out
    return go


@pytest.fixture
def rows(tmp_path):
    return lambda: leaf_collect.read_rows(tmp_path / "private" / "diary.csv")


def test_everything_comes_once_however_often_it_is_asked(node, run, rows):
    node.start(at=MARK)
    node.live(700, tips=2)                            # three portions
    code, said = run()
    assert code == 0 and said.count("\n") == 1
    assert "700 new lines" in said and "no gaps" in said
    assert [row["line"] for row in rows()] == list(range(1, 701))
    node.live(5)
    assert "5 new lines" in run()[1]
    code, said = run()
    assert code == 0 and "nothing new" in said and "705 lines in all" in said
    got = rows()
    assert [row["line"] for row in got] == list(range(1, 706))
    assert sum(row["tips"] for row in got) == 1400
    assert got[0]["time_utc"] == "2027-01-15T08:05:00Z" and got[0]["time_from"] == "node"
    assert (got[0]["distance_cm"], got[0]["distance_state"], got[0]["rain_switch"]) == (
        "50.0", "ok", "ok")


def test_a_cut_connection_is_tried_again_and_loses_nothing(node, run, rows):
    node.start(at=MARK)
    node.live(600)
    node.cut_off = 2
    assert run()[0] == 0
    assert len(rows()) == 600


def test_what_came_before_the_connection_broke_is_kept(node, run, rows, monkeypatch):
    node.start(at=MARK)
    node.live(600)
    asked = []
    fetch = leaf_collect.fetch

    def breaks(address, start):
        asked.append(start)
        if len(asked) == 3:
            raise leaf_collect.LeafAway("gone")
        return fetch(address, start)

    monkeypatch.setattr(leaf_collect, "fetch", breaks)
    code, said = run()
    assert code == 1 and "run this again" in said and len(rows()) == 256
    assert run()[0] == 0
    assert [row["line"] for row in rows()] == list(range(1, 601))


def test_a_power_cut_is_a_gap_from_the_last_line_to_power_on(node, run, rows):
    node.start(at=MARK)
    node.live(12)
    node.start(at=MARK + 3600 + 1800)                 # half an hour later the power is back
    node.live(3)
    code, said = run()
    (gap,) = leaf_collect.gaps(rows())
    assert (gap["start"], gap["end"]) == (datetime(2027, 1, 15, 9, 0, tzinfo=timezone.utc),
                                          datetime(2027, 1, 15, 9, 30, tzinfo=timezone.utc))
    assert "Gaps: " in said and "power off or restart" in said and said.count("\n") == 1


def test_lines_from_before_the_clock_was_set_get_their_time(node, run, rows):
    node.live(2)                                      # start-up 1: no clock, ever
    node.start()                                      # start-up 2: the clock comes later
    node.live(3)
    node.on = MARK
    node.live(2)
    run()
    got = rows()
    assert [row["time_from"] for row in got] == ["", "", "run", "run", "run", "node", "node"]
    assert [row["time_utc"][11:16] for row in got[2:]] == ["08:05", "08:10", "08:15", "08:20",
                                                          "08:25"]


def test_this_computers_clock_stands_in_while_the_leaf_has_none(node, run, rows, monkeypatch):
    node.live(2)
    monkeypatch.setattr(leaf_collect, "datetime", type("Now", (datetime,), {
        "now": classmethod(lambda cls, tz: datetime.fromtimestamp(MARK, tz))}))
    code, said = run()
    assert "clock is not set" in said
    assert [(row["time_utc"], row["time_from"]) for row in rows()] == [
        ("2027-01-15T07:55:00Z", "laptop"), ("2027-01-15T08:00:00Z", "laptop")]
    node.on = MARK - 600                              # then its clock is set, 2 s apart from ours
    node.on += 2
    node.live(1)
    run()
    assert [(row["time_utc"][11:], row["time_from"]) for row in rows()] == [
        ("07:55:02Z", "run"), ("08:00:02Z", "run"), ("08:05:02Z", "node")]


def test_lines_overwritten_before_they_were_fetched_are_said(node, run, rows, monkeypatch):
    monkeypatch.setattr(diary_module, "LINES_PER_FILE", 10)
    node.start(at=MARK)
    node.live(12)
    run()
    node.live(20)
    node.diary._drop_oldest()
    node.diary._drop_oldest()
    code, said = run()
    assert "8 lines lost" in said and [row["line"] for row in rows()][11:13] == [12, 21]
    (gap,) = leaf_collect.gaps(rows())
    assert (gap["end"] - gap["start"]).total_seconds() == 8 * 300


def test_a_line_lost_just_after_a_restart_is_in_the_gap():
    def row(line, boot, uptime, minute):
        return {"diary": "0a1b2c3d", "line": line, "boot": boot, "uptime_s": uptime,
                "time_utc": f"2027-01-15T08:{minute:02d}:00Z"}

    (gap,) = leaf_collect.gaps([row(7, 1, 2100, 10), row(9, 2, 600, 40)])
    assert (gap["start"].minute, gap["end"].minute, gap["why"]) == (10, 35, "1 line lost")
    (gap,) = leaf_collect.gaps([row(7, 1, 2100, 10), row(8, 2, 600, 40)])
    assert (gap["start"].minute, gap["end"].minute) == (10, 30)


def test_a_first_visit_after_the_start_was_overwritten(node, run, monkeypatch):
    monkeypatch.setattr(diary_module, "LINES_PER_FILE", 10)
    node.start(at=MARK)
    node.live(12)
    node.diary._drop_oldest()
    assert "10 older lines already overwritten" in run()[1]


@pytest.mark.parametrize("lines_after", [3, 40])
def test_a_leaf_with_an_empty_flash_starts_another_diary(node, run, rows, lines_after):
    node.start(at=MARK)
    node.live(20)
    run()
    shutil.rmtree(node.flash / "diary_0a1b2c3d")
    node.new_id = "99999999"
    node.start(at=MARK + 86_400)
    node.live(lines_after)
    code, said = run()
    assert code == 0 and f"{lines_after} new lines" in said and "a new diary" in said
    assert [row["line"] for row in rows()] == [*range(1, 21), *range(1, lines_after + 1)]
    assert "nothing new" in run()[1]


def test_a_damaged_line_is_left_out_and_said_once(node, run, rows):
    node.start(at=MARK)
    node.live(5)
    name = node.flash / "diary_0a1b2c3d" / "000001.txt"
    text = bytearray(name.read_bytes())
    text[2 * 64 + 20] = 0xFF
    name.write_bytes(text)
    assert "Damaged and left out: 3" in run()[1]
    assert [row["line"] for row in rows()] == [1, 2, 4, 5]
    assert "nothing new" in run()[1]


def test_a_file_that_cannot_be_replaced_stays_as_it_was(node, run, rows, monkeypatch):
    node.start(at=MARK)
    node.live(5)
    run()
    node.live(5)

    def locked(source, target):
        raise PermissionError("open in a spreadsheet")

    with monkeypatch.context() as patch:
        patch.setattr(leaf_collect.os, "replace", locked)
        code, said = run()
    assert code == 2 and "close it" in said and len(rows()) == 5
    assert "5 new lines" in run()[1] and len(rows()) == 10


def test_nobody_at_home(tmp_path, capsys):
    code = leaf_collect.main(["--folder", str(tmp_path / "private"), "--address", "127.0.0.1:9"])
    assert code == 1 and "Nothing was changed" in capsys.readouterr().out
    assert not (tmp_path / "private").exists()


@pytest.mark.parametrize("answer", [
    b"HTTP/1.0 200 OK\r\nContent-Length: 13\r\n\r\n<html></html>",
    b"HTTP/1.0 200 OK\r\nContent-Length: 2\r\n\r\n{}",
    b"HTTP/1.0 200 OK\r\nContent-Length: 4\r\n\r\nnull",
    b"HTTP/1.0 404 Not Found\r\nContent-Length: 2\r\n\r\n{}",
])
def test_an_answer_that_is_no_diary_changes_nothing(node, run, tmp_path, answer):
    node.leaf.behaviours[0] = answer_raw(answer)
    code, said = run()
    assert code == 2 and not (tmp_path / "private" / "diary.csv").exists()
    assert ("no diary yet" in said) == (b"404" in answer)


def test_a_csv_that_another_program_changed_is_not_overwritten(node, run, tmp_path):
    node.start(at=MARK)
    node.live(3)
    run()
    path = tmp_path / "private" / "diary.csv"
    path.write_text(path.read_text().replace("2027-01-15T", "15/01/2027 "))
    before = path.read_bytes()
    code, said = run()
    assert code == 2 and "move it away" in said and path.read_bytes() == before


def test_every_cell_of_a_line_lands_in_its_column():
    raw = b"    12,1800000300,    3,     600,    7, 41.5,  8.5, 312, 650,es\n"
    row = leaf_collect.parse(raw, "0a1b2c3d", 12)
    assert row == {"diary": "0a1b2c3d", "line": 12, "time_utc": "2027-01-15T08:05:00Z",
                   "time_from": "node", "boot": 3, "uptime_s": 600, "tips": 7,
                   "distance_cm": "41.5", "depth_cm": "8.5", "pings_good": 312, "pings": 650,
                   "distance_state": "no_echo", "rain_switch": "stuck_closed"}
    assert leaf_collect.parse(raw, "0a1b2c3d", 13) is None


@pytest.mark.parametrize("key, value", [
    ("lines", -1), ("lines", True), ("boot", "1"), ("columns", "line,utc"), ("diary", "../../x"),
    ("diary", 5), ("last", None)])
def test_a_head_that_cannot_be_right_is_refused(node, run, tmp_path, key, value):
    size, parts = node.diary.answer(0, {"uptime_s": 0})
    head = {**json.loads(b"".join(parts)), key: value}
    body = json.dumps(head).encode() + b"\n"
    node.leaf.behaviours[0] = answer_raw(logic.http_head(200, "text/plain", len(body)) + body)
    assert run()[0] == 2 and not (tmp_path / "private").exists()


def test_many_gaps_are_told_shortly(node, run, rows):
    for start in range(7):
        node.start(at=MARK + start * 7200)
        node.live(2)
    code, said = run()
    assert said.count("power off or restart") == 4 and "and 2 more" in said


def test_the_address_is_remembered(node, tmp_path, run, capsys):
    node.start(at=MARK)
    node.live(1)
    run()
    assert leaf_collect.main(["--folder", str(tmp_path / "private")]) == 0


def test_the_columns_are_those_of_the_firmware_and_the_folder_is_private():
    assert leaf_collect.COLUMNS == diary_module.COLUMNS
    assert leaf_collect.WIDTH == diary_module.WIDTH
    assert set(leaf_collect.STATES) == {*diary_module.LETTERS.values(), "-"}
    assert all(leaf_collect.STATES[letter] == name
               for name, letter in diary_module.LETTERS.items())
    ignored = (Path(leaf_collect.__file__).parent.parent / ".gitignore").read_text()
    assert re.search(r"^/leaf_diary/$", ignored, flags=re.MULTILINE)
