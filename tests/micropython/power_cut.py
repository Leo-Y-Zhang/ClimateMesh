"""The power fails at every single step the flash chip makes while the diary is written.

Run by the real MicroPython (docs/leaf_node.md, "What has been checked"):

    docker run --rm -v "$PWD:/w:ro" -w /w/tests/micropython micropython/unix:v1.29.0 \
        -X heapsize=64m power_cut.py

After each cut the chip is mounted again as at power-on. Every line that was
acknowledged must be there, whole and in order; the one being written is there
whole or not at all; config.py is untouched; and the numbers go on.
"""

import sys

import pico

sys.path.insert(0, pico.FIRMWARE)
import leaf_diary
from leaf_diary import Diary, Span

SETTINGS = b"WIFI_PASSWORD = 'stand-in'\n" * 20
TEARS = (0.0, 0.5, 1.0, None)        # the step not done, half done, done, or rubbish


def open_diary():
    return Diary("/pico/", "0a1b2c3d")


def add(diary, tips):
    span = Span()
    span.add(50.0, 0.0, "ok", 5, 5)
    return diary.add(1800000000, 300, tips, span)


def fresh(blocks, lines):
    """A chip with config.py and this many lines on it."""
    flash = pico.Flash(blocks)
    pico.mount(flash, new=True)
    with open("/pico/config.py", "wb") as file:
        file.write(SETTINGS)
    if lines is not None:
        diary = open_diary()
        for _ in range(lines):
            assert add(diary, 0)
    return flash


def check(flash, known, what):
    """Start again after the cut; returns the numbers of the lines that are there."""
    pico.mount(flash)
    with open("/pico/config.py", "rb") as file:
        assert file.read() == SETTINGS, (what, "config.py was damaged")
    diary = open_diary()
    info, lines = pico.lines_of(lambda start: diary.answer(start, {}))
    assert diary.problem is None, (what, diary.problem)
    assert info["last"] in (known, known + 1), (what, info["last"], known)
    first = info["first"]
    for number, line in enumerate(lines, first):
        cells = line.split(",")
        assert len(cells) == 10 and int(cells[0]) == number and cells[9] == "oo", (what, line)
    for _ in range(2):
        assert add(diary, 0), (what, diary.problem)
    again = open_diary()
    assert (again.last, again.boot) == (info["last"] + 2, diary.boot + 1), (what, "after the cut")
    return first, info["last"]


def every_step(what, flash, known, act):
    """Cut the power at step 1, 2, 3 ... of ``act`` until it gets through; returns the steps."""
    image, step, kept = bytes(flash.data), 0, set()
    while True:
        step += 1
        for torn in TEARS:
            flash.power_on()
            flash.data[:] = image
            pico.mount(flash)
            flash.cut_at, flash.torn = step, torn
            act()
            died = flash.dead
            if not died:
                flash.power_on()
                return step - 1, kept
            flash.power_on()
            kept.add(check(flash, known, (what, step, torn)))


def first_start():
    flash = fresh(64, None)
    steps, _ = every_step("first start", flash, 0, lambda: add(open_diary(), 0))
    print("first start, folder and first line: cut at each of", steps, "steps: ok")


def one_more_line():
    for lines in (0, 1, 3, 4, 5, 15, 16, 62, 63, 64, 65, 127, 128, 500, 1022, 1023, 1024, 1025):
        flash = fresh(64, lines)
        steps, kept = every_step("line %d" % (lines + 1), flash, lines,
                                 lambda: add(open_diary(), 0))
        assert steps >= 1, "nothing was written"
        print("line %4d: cut at each of %2d steps, four ways: ok; line there after %s"
              % (lines + 1, steps, sorted({last for _, last in kept})))


def the_oldest_goes():
    """A full flash: the step that deletes the oldest file is among those cut."""
    leaf_diary.LINES_PER_FILE = 256
    flash = fresh(32, 0)
    diary = open_diary()
    lines = 0
    while len(diary.files) < 2 or diary.files[0][0] == 1 or diary.files[-1][1] < 256:
        assert add(diary, 0)
        lines += 1
    first = diary.files[0][0]
    steps, kept = every_step("full flash", flash, lines, lambda: add(open_diary(), 0))
    firsts = {start for start, _ in kept}
    assert firsts == {first, first + 256}, firsts
    print("full flash after %d lines: cut at each of %d steps: ok; oldest line %s"
          % (lines, steps, sorted(firsts)))
    leaf_diary.LINES_PER_FILE = 1024


def many_cuts_in_a_row(cuts=400):
    """Power that comes and goes for weeks: what was acknowledged is never lost."""
    flash = fresh(96, 0)
    seed, told, boots = 1, 0, 0
    while boots < cuts:
        diary = open_diary()
        assert diary.last in (told, told + 1), (boots, diary.last, told)
        told = diary.last
        seed = seed * 1103515245 + 12345 & 0x7FFFFFFF
        flash.cut_at, flash.torn = 1 + (seed >> 8) % 60, TEARS[seed >> 4 & 3]
        while not flash.dead:
            add(diary, 0)
            if not flash.dead:
                told = diary.last
        flash.power_on()
        pico.mount(flash)
        boots += 1
    first, last = check(flash, open_diary().last, "many cuts")
    assert first == 1
    print("%d power cuts in a row while writing: %d lines, none lost, none torn" % (cuts, last))


first_start()
one_more_line()
the_oldest_goes()
many_cuts_in_a_row()
print("POWER CUT: PASS")
