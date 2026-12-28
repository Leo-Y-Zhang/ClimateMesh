"""The leaf node's diary: one line every five minutes, kept on the Pico's own flash.

A leaf that stands outside alone, with nobody asking for its readings, still
remembers the rain and the water level. scripts/leaf_collect.py fetches the
lines later through GET /log. This file runs unchanged on the Pico
(MicroPython) and on a laptop (CPython), where tests/test_leaf_diary.py checks
it; tests/micropython/ runs it on a simulated flash chip.

What happens when things go wrong:

  * Power fails while a line is written. Each line is one append to one file,
    and the Pico's file system (littlefs) keeps the old file until the new one
    is complete. So the last line is there whole or not at all. Half a line, if
    one is ever found, is never written behind: the next line starts a new file.
  * How much a power cut costs: at most the five minutes since the last line,
    because every line is written at once. One line costs about one erase of a 4
    KB block, spread over all free blocks: 50 erases a block in three months, and
    under 500 on the busiest one (tests/micropython/ninety_days.py checks that), of
    the 100,000 the flash is made for. Gathering an hour in memory would save wear
    that does not matter and could lose an hour of rain.
  * The clock is not set (no Wi-Fi after a power cut). The line has no time, but
    it has the number of this start-up and the seconds since power-on, so its
    time can be worked out from any later line, or answer, of the same start-up.
  * The flash fills. The oldest file (1,024 lines, three and a half days) is
    deleted when under 15% of the flash is free. A Pico 2 W keeps 114 days.
  * A line cannot be written. Its tips are added to the next line.
"""

import json
import os

EVERY_S = 300                # one line every five minutes
WIDTH = 64                   # bytes in a line, so that any line is found without searching
LINES_PER_FILE = 1024
LINES_PER_ANSWER = 256       # at most this many in one answer to GET /log
KEEP_FREE_PERCENT = 15
NO_SPACE = 28                # the error number of a full disk (ENOSPC)
COLUMNS = ("line,utc,boot,uptime_s,tips,distance_cm,depth_cm,pings_good,pings,states")
# The first letter of ``states``: what most measurements of the five minutes said.
# The second one: s when the rain switch was stuck closed (no tip can be counted), else o.
LETTERS = {"ok": "o", "no_signal": "s", "no_echo": "e", "too_close": "c", "too_far": "f"}


def seconds_to_next_line(utc):
    """How long until the clock's next five-minute mark, but at least 30 seconds.

    Lines on the marks add up to the same clock hours as an official gauge.
    """
    wait = EVERY_S - utc % EVERY_S
    return wait if wait >= 30 else wait + EVERY_S


def _middle(values):
    ordered = sorted(values)
    middle = len(ordered) // 2
    return (ordered[middle] + ordered[-middle - 1]) / 20 if ordered else None


def _cell(value):
    """One decimal in at most five characters; empty when there is none or it does not fit."""
    text = "" if value is None else "%.1f" % value
    return text if len(text) <= 5 else ""


class Span:
    """What was measured since the last line."""

    def __init__(self):
        self.clear()

    def clear(self):
        self.distances = []              # in whole tenths of a centimetre: small in memory
        self.depths = []
        self.states = {}
        self.good = self.pings = 0
        self.rain_switch_stuck = False

    def add(self, distance_cm, depth_cm, status, good, pings):
        """One measurement, as LeafNode.measure() reports it."""
        self.good += good
        self.pings += pings
        letter = LETTERS[status]
        self.states[letter] = self.states.get(letter, 0) + 1
        if distance_cm is not None:
            if len(self.distances) >= 400:       # only when no line can be written for long
                del self.distances[0], self.depths[0]
            self.distances.append(round(distance_cm * 10))
            self.depths.append(round(depth_cm * 10))

    def cells(self):
        """The last five cells of the line: the medians, the pings and the two letters."""
        seen = max(sorted(self.states), key=self.states.get) if self.states else "-"
        return "%5s,%5s,%4d,%4d,%s%s" % (
            _cell(_middle(self.distances)), _cell(_middle(self.depths)), min(self.good, 9999),
            min(self.pings, 9999), seen, "s" if self.rain_switch_stuck else "o")


class Diary:
    """Numbered lines in files of 1,024 in a folder of their own.

    The folder is named after the diary (diary_ and eight letters), so a diary
    started again on an empty flash is told apart from the old one. A file is
    named after its first line. ``root`` ends in "/". ``space()`` gives
    os.statvfs() of the flash.
    """

    def __init__(self, root, new_id, space=None):
        self.root = root
        self.new_id = new_id
        self.space = space or (lambda: os.statvfs(root))
        self.id = None
        self.files = []                  # [number of the first line, whole lines], oldest first
        self.boot = 1                    # this start-up: one more than that of the last line
        self.problem = None
        self.write_errors = 0
        self._tips_told = 0              # tips of this start-up that are in the diary already
        self._open()

    # --- Files ---

    def _open(self):
        try:
            folders = [name for name in os.listdir(self.root) if name.startswith("diary_")]
            if not folders:
                folders = ["diary_" + self.new_id]
                os.mkdir(self.root + folders[0])
            self.folder = self.root + folders[0] + "/"
            firsts = []
            for name in os.listdir(self.folder):
                if len(name) == 10 and name[:6].isdigit():
                    firsts.append(int(name[:6]))
            self.files = [[first, self._whole_lines(first)] for first in sorted(firsts)]
            self.boot = self._last_boot() + 1
            self.id = folders[0][6:]
        except OSError as error:
            self.problem = repr(error)

    def _path(self, first):
        return "%s%06d.txt" % (self.folder, first)

    def _whole_lines(self, first):
        return os.stat(self._path(first))[6] // WIDTH

    @property
    def last(self):
        """The number of the newest line; 0 in an empty diary."""
        return self.files[-1][0] + self.files[-1][1] - 1 if self.files else 0

    def _last_boot(self):
        for first, lines in reversed(self.files):
            with open(self._path(first), "rb") as file:
                while lines:
                    lines -= 1
                    file.seek(lines * WIDTH)
                    try:
                        return int(file.read(WIDTH).decode().split(",")[2])
                    except (ValueError, IndexError):       # a damaged line: ask the one before
                        pass
        return 0

    def _drop_oldest(self):
        """Delete the oldest file. True if there was one to delete.

        The newest one with a line in it stays: the numbers go on from there.
        """
        if len(self.files) < 2 or not self.files[1][1]:
            return False
        os.remove(self._path(self.files[0][0]))
        del self.files[0]
        return True

    def _new_file(self):
        total, free = self.space()[2:4]
        while free * 100 < total * KEEP_FREE_PERCENT and self._drop_oldest():
            free = self.space()[3]
        self.files.append([self.last + 1, 0])

    # --- Writing ---

    def add(self, utc, uptime_s, tips_total, span):
        """Write the line of the last five minutes. True if it is on the flash.

        ``utc`` is None while the clock is not set; ``tips_total`` counts since
        power-on. If the line cannot be written, ``span`` and the tips wait for
        the next one.
        """
        if self.id is None:
            self._open()
        if self.id is None:
            return False
        cells = "%5d,%8d,%5d,%s\n" % (
            min(self.boot, 99999), min(uptime_s, 99999999),
            min(max(0, tips_total - self._tips_told), 99999), span.cells())
        clock = "" if utc is None or utc > 9999999999 else str(utc)
        for _ in range(2):
            try:
                self._append(clock, cells)
            except OSError as error:
                self.write_errors += 1
                self.problem = repr(error)
                try:
                    if error.errno == NO_SPACE and self._drop_oldest():
                        continue
                except OSError:
                    pass
                return False
            self._tips_told = tips_total
            span.clear()
            return True
        return False

    def _append(self, clock, cells):
        if (not self.files or self.files[-1][1] >= LINES_PER_FILE
                or os.stat(self._path(self.files[-1][0]))[6] % WIDTH and self.files[-1][1]):
            self._new_file()
        first, lines = self.files[-1]
        try:
            # A file without a whole line in it is started again from nothing.
            with open(self._path(first), "ab" if lines else "wb") as file:
                file.write(("%6d,%10s,%s" % (first + lines, clock, cells)).encode())
        finally:
            try:
                self.files[-1][1] = self._whole_lines(first)
            except OSError:                       # it could not even be created
                del self.files[-1]
        if self.last != first + lines:
            raise OSError("line %d was not written" % (first + lines))

    # --- Reading ---

    def answer(self, start, info):
        """GET /log?from=start as (size in bytes, the parts to send).

        One line of JSON (``info`` and what this diary holds), then up to 256
        lines of the diary from number ``start`` on, or from the oldest one kept.
        The number only ever picks a line: no file can be asked for by its name.
        """
        first = count = 0
        for first, lines in self.files:
            count = first + lines - max(start, first)
            if count > 0:
                break
        count = max(0, min(count, LINES_PER_ANSWER))
        start = max(start, first)
        head = dict(info)
        head.update({
            "diary": self.id, "first": self.files[0][0] if self.files else 1, "last": self.last,
            "from": start, "lines": count, "boot": self.boot, "every_s": EVERY_S,
            "columns": COLUMNS, "write_errors": self.write_errors, "problem": self.problem})
        head = json.dumps(head).encode() + b"\n"
        return len(head) + count * WIDTH, self._parts(head, first, start, count)

    def _parts(self, head, first, start, count):
        yield head
        if count:
            with open(self._path(first), "rb") as file:
                file.seek((start - first) * WIDTH)
                left = count * WIDTH
                while left:
                    part = file.read(min(left, 1024))
                    if not part:
                        raise OSError("the diary ended early")
                    left -= len(part)
                    yield part
