"""The leaf node's diary (firmware/leaf_node/leaf_diary.py) checked under CPython.

tests/micropython/ runs the same file under the real MicroPython on a simulated
flash chip, with the power cut at every point of a write and over 90 days.
"""

from __future__ import annotations

import errno
import json
import re

import pytest

from tests.leaf_fakes import FIRMWARE
from tests.leaf_fakes import diary as diary_module

Diary, Span = diary_module.Diary, diary_module.Span
WIDTH = diary_module.WIDTH
PLENTY = (4096, 4096, 640, 600)


def open_diary(folder, space=PLENTY, new_id="0a1b2c3d"):
    return Diary(str(folder) + "/", new_id=new_id, space=lambda: space)


def heard(*distances, depth=0.0, good=5, pings=5):
    span = Span()
    for distance in distances:
        if distance is None:
            span.add(None, None, "no_echo", 0, pings)
        else:
            span.add(distance, depth, "ok", good, pings)
    return span


def fill(diary, count, tips=0):
    for i in range(count):
        assert diary.add(None, 300 * (i + 1), tips, heard(50.0))


def read_all(diary, start=0):
    lines = []
    while True:
        size, parts = diary.answer(start, {})
        body = b"".join(parts)
        assert len(body) == size
        head, _, rest = body.partition(b"\n")
        info = json.loads(head)
        got = rest.decode("ascii", "replace").splitlines()
        assert len(got) == info["lines"]
        if not got:
            return info, lines
        lines += got
        start = info["from"] + len(got)


def numbers(lines):
    return [int(line.split(",")[0]) for line in lines]


# --- One line --------------------------------------------------------------------

def test_a_line_holds_what_the_node_saw_in_the_last_five_minutes(tmp_path):
    diary = open_diary(tmp_path)
    span = Span()
    for distance, depth in ((31.4, 0.0), (29.0, 2.4), (28.0, 3.4)):
        span.add(distance, depth, "ok", 5, 5)
    span.add(None, None, "no_echo", 1, 5)
    assert diary.add(1_800_000_000, 86_400, 3, span)
    _, (line,) = read_all(diary)
    assert [cell.strip() for cell in line.split(",")] == [
        "1", "1800000000", "1", "86400", "3", "29.0", "2.4", "16", "20", "oo"]
    assert len(line) + 1 == WIDTH


def test_the_tips_are_those_since_the_last_line(tmp_path):
    diary = open_diary(tmp_path)
    for total in (4, 4, 9):
        diary.add(None, 300, total, heard(50.0))
    assert [int(line.split(",")[4]) for line in read_all(diary)[1]] == [4, 0, 5]


def test_each_line_starts_a_new_five_minutes(tmp_path):
    diary = open_diary(tmp_path)
    span = heard(40.0)
    diary.add(None, 300, 0, span)
    span.add(60.0, 0.0, "ok", 4, 5)
    diary.add(None, 600, 0, span)
    diary.add(None, 900, 0, span)                 # nothing at all was measured
    cells = [[c.strip() for c in line.split(",")[5:]] for line in read_all(diary)[1]]
    assert cells == [["40.0", "0.0", "5", "5", "oo"], ["60.0", "0.0", "4", "5", "oo"],
                     ["", "", "0", "0", "-o"]]


def test_no_clock_and_no_echo_leave_the_cells_empty_and_say_why(tmp_path):
    diary = open_diary(tmp_path)
    span = Span()
    span.add(None, None, "no_echo", 0, 5)
    span.add(None, None, "too_close", 1, 5)
    span.add(None, None, "too_close", 0, 5)
    span.rain_switch_stuck = True
    diary.add(None, 300, 0, span)
    diary.add(None, 600, 0, span)
    cells = [cell.strip() for cell in read_all(diary)[1][0].split(",")]
    assert (cells[1], cells[5], cells[6], cells[7], cells[8]) == ("", "", "", "1", "15")
    assert cells[9] == "cs"          # mostly too close; the rain switch was stuck closed
    assert read_all(diary)[1][1].endswith("-o")   # said once: the next line looks again


def test_no_value_can_break_the_width_of_a_line(tmp_path):
    diary = open_diary(tmp_path)
    span = Span()
    span.add(400.0, -12345.6, "ok", 99_999, 99_999)
    diary.add(10**11, 10**9, 10**7, span)
    diary.add(None, 300, 10**7, heard(50.0))
    first, second = read_all(diary)[1]
    assert len(first) == len(second) == WIDTH - 1
    assert second.startswith("     2,")


def test_far_ground_is_written_and_what_does_not_fit_is_left_empty(tmp_path):
    diary = open_diary(tmp_path)
    for distance, depth in ((399.9, 123.4), (400.0, 1000.0)):
        span = Span()
        span.add(distance, depth, "ok", 5, 5)
        diary.add(None, 300, 0, span)
    cells = [[c.strip() for c in line.split(",")[5:7]] for line in read_all(diary)[1]]
    assert cells == [["399.9", "123.4"], ["400.0", ""]]


def test_the_middle_and_the_commonest_of_many_measurements(tmp_path):
    diary = open_diary(tmp_path)
    diary.add(None, 300, 0, heard(90.0, 10.0, 41.0, 40.0, 42.0, 43.0, 11.0))
    span = heard(None, None, None)
    span.add(None, None, "too_close", 0, 5)
    span.add(50.0, 0.0, "ok", 3, 5)
    diary.add(None, 600, 0, span)
    cells = [[c.strip() for c in line.split(",")[5:]] for line in read_all(diary)[1]]
    assert cells[0][0] == "41.0"
    assert cells[1] == ["50.0", "0.0", "3", "25", "eo"]       # one depth, but mostly no echo


def test_a_span_stays_small_when_no_line_can_be_written():
    span = Span()
    for _ in range(5000):
        span.add(50.0, 0.0, "ok", 5, 5)
    assert len(span.distances) == len(span.depths) <= 400


# --- After a restart ---------------------------------------------------------------

def test_the_numbers_go_on_after_a_restart_and_the_start_is_counted(tmp_path):
    fill(open_diary(tmp_path), 3)
    again = open_diary(tmp_path, new_id="ffffffff")
    assert (again.id, again.last, again.boot) == ("0a1b2c3d", 3, 2)
    again.add(None, 300, 1, heard(50.0))
    lines = read_all(open_diary(tmp_path))[1]
    assert numbers(lines) == [1, 2, 3, 4]
    assert [int(line.split(",")[2]) for line in lines] == [1, 1, 1, 2]


def test_restarts_that_write_nothing_leave_no_trace(tmp_path):
    fill(open_diary(tmp_path), 1)
    for _ in range(50):
        open_diary(tmp_path)
    assert (open_diary(tmp_path).last, open_diary(tmp_path).boot) == (1, 2)


def the_files(tmp_path):
    return sorted((tmp_path / "diary_0a1b2c3d").iterdir())


@pytest.mark.parametrize("whole", [0, 2])
def test_nothing_is_written_behind_half_a_line(tmp_path, whole):
    diary = open_diary(tmp_path)
    fill(diary, whole + 1)
    name = the_files(tmp_path)[0]
    name.write_bytes(name.read_bytes()[:whole * WIDTH + 13])
    diary = open_diary(tmp_path)
    fill(diary, 2)
    assert numbers(read_all(open_diary(tmp_path))[1]) == list(range(1, whole + 3))


def test_an_empty_file_left_by_a_cut_is_used(tmp_path):
    fill(open_diary(tmp_path), 2)
    (tmp_path / "diary_0a1b2c3d" / "000003.txt").write_bytes(b"")
    (tmp_path / "diary_0a1b2c3d" / "note.txt").write_bytes(b"not ours")
    (tmp_path / "diary_0a1b2c3d" / "abcdef.txt").write_bytes(b"not ours")
    diary = open_diary(tmp_path)
    assert (diary.last, diary.boot) == (2, 2)
    fill(diary, 1)
    assert numbers(read_all(open_diary(tmp_path))[1]) == [1, 2, 3]


def test_a_damaged_last_line_does_not_stop_the_next_start(tmp_path):
    fill(open_diary(tmp_path), 3)
    name = the_files(tmp_path)[0]
    name.write_bytes(name.read_bytes()[:-WIDTH] + b"\xff" * WIDTH)
    diary = open_diary(tmp_path)
    assert (diary.last, diary.boot) == (3, 2)


# --- A full or broken flash ------------------------------------------------------------

def test_when_the_flash_fills_the_oldest_file_goes_first(tmp_path, monkeypatch):
    monkeypatch.setattr(diary_module, "LINES_PER_FILE", 4)
    diary = open_diary(tmp_path)
    fill(diary, 12)
    diary.space = lambda: (4096, 4096, 640, 95 if len(the_files(tmp_path)) > 1 else 96)
    fill(diary, 1)
    info, lines = read_all(diary)
    assert numbers(lines) == [9, 10, 11, 12, 13]
    assert (info["first"], info["last"]) == (9, 13)
    assert open_diary(tmp_path).last == 13


def test_the_last_lines_are_kept_even_on_a_full_flash(tmp_path, monkeypatch):
    monkeypatch.setattr(diary_module, "LINES_PER_FILE", 4)
    diary = open_diary(tmp_path, space=(4096, 4096, 640, 0))
    fill(diary, 9)
    assert numbers(read_all(diary)[1]) == [5, 6, 7, 8, 9]


def failing_open(monkeypatch, code, times):
    """The next ``times`` files opened for writing fail with this error code."""
    left = [times]

    def fake(path, mode="r"):
        if mode in ("ab", "wb") and left[0]:
            left[0] -= 1
            raise OSError(code, "stand-in")
        return open(path, mode)

    monkeypatch.setattr(diary_module, "open", fake, raising=False)


def test_a_line_that_could_not_be_written_is_made_up_by_the_next(tmp_path, monkeypatch):
    diary = open_diary(tmp_path)
    fill(diary, 1, tips=2)
    failing_open(monkeypatch, errno.EIO, 1)
    span = heard(40.0)
    assert not diary.add(None, 600, 5, span)
    span.add(42.0, 0.0, "ok", 5, 5)
    assert diary.add(None, 900, 6, span)
    info, lines = read_all(diary)
    assert info["write_errors"] == 1 and "5" in info["problem"]
    assert [int(line.split(",")[4]) for line in lines] == [2, 4]
    assert lines[-1].split(",")[5].strip() == "41.0"


def test_only_a_full_flash_costs_old_lines(tmp_path, monkeypatch):
    monkeypatch.setattr(diary_module, "LINES_PER_FILE", 2)
    diary = open_diary(tmp_path)
    fill(diary, 6)
    failing_open(monkeypatch, errno.EIO, 5)
    for _ in range(5):
        assert not diary.add(None, 300, 0, heard(50.0))
    assert len(read_all(diary)[1]) == 6                # a broken write deletes nothing
    failing_open(monkeypatch, errno.ENOSPC, 1)
    assert diary.add(None, 300, 0, heard(50.0))
    assert numbers(read_all(diary)[1]) == [3, 4, 5, 6, 7]


def test_a_diary_that_cannot_be_opened_is_tried_again(tmp_path):
    missing = tmp_path / "not-there"
    diary = open_diary(missing)
    assert diary.id is None and diary.problem
    assert not diary.add(None, 300, 1, heard(50.0))
    info, lines = read_all(diary)
    assert info["diary"] is None and lines == []
    missing.mkdir()
    assert diary.add(None, 600, 1, heard(50.0))
    assert read_all(diary)[1][0].split(",")[4].strip() == "1"


# --- Reading it back -------------------------------------------------------------------

def test_lines_come_in_portions_from_the_one_asked_for(tmp_path, monkeypatch):
    monkeypatch.setattr(diary_module, "LINES_PER_FILE", 10)
    monkeypatch.setattr(diary_module, "LINES_PER_ANSWER", 4)
    diary = open_diary(tmp_path)
    fill(diary, 23)
    _, parts = diary.answer(8, {"boot_id": "x"})
    info = json.loads(b"".join(parts).split(b"\n", 1)[0])
    assert (info["from"], info["lines"], info["first"], info["last"]) == (8, 3, 1, 23)
    assert info["columns"].count(",") == 9 and info["boot_id"] == "x" and info["boot"] == 1
    assert numbers(read_all(diary)[1]) == list(range(1, 24))
    assert numbers(read_all(diary, 23)[1]) == [23]
    assert read_all(diary, 24)[1] == read_all(diary, 10**9)[1] == []


def test_an_empty_diary_answers_too(tmp_path):
    info, lines = read_all(open_diary(tmp_path))
    assert lines == [] and (info["first"], info["last"], info["lines"]) == (1, 0, 0)
    assert info["diary"] == "0a1b2c3d"


def test_an_answer_is_read_in_small_pieces(tmp_path):
    diary = open_diary(tmp_path)
    fill(diary, 300)
    size, parts = diary.answer(1, {})
    pieces = [len(part) for part in parts]
    assert sum(pieces) == size and max(pieces) <= 1024
    assert size - pieces[0] == diary_module.LINES_PER_ANSWER * WIDTH


# --- When the next line is due -----------------------------------------------------------

@pytest.mark.parametrize("utc, wait", [
    (1_800_000_000, 300),            # exactly on a five-minute mark
    (1_800_000_001, 299),
    (1_800_000_269, 31),
    (1_800_000_298, 302),            # the clock was set back two seconds: not a second line
])
def test_lines_fall_on_the_five_minute_marks_of_the_clock(utc, wait):
    assert diary_module.seconds_to_next_line(utc) == wait


def test_the_diary_imports_nothing_but_json_and_os():
    text = (FIRMWARE / "leaf_diary.py").read_text(encoding="utf-8")
    assert re.findall(r"^\s*(?:import|from) (\w+)", text, flags=re.MULTILINE) == ["json", "os"]
