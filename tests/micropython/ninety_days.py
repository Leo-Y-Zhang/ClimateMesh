"""Ninety days alone: the real firmware loop, MicroPython and file system on a simulated Pico.

Run by the real MicroPython (docs/leaf_node.md, "What has been checked"):

    docker run --rm -v "$PWD:/w:ro" -w /w/tests/micropython micropython/unix:v1.29.0 \
        -X heapsize=128m ninety_days.py

Rain falls (with bouncing switches), the Wi-Fi and the internet come and go, and
the power fails twelve times, some of them in the middle of a write. Then every
tip that fell while the power was on is looked for in the diary. The node
measures once a minute here instead of every two seconds, to keep the run short.
"""

import gc
import os

import pico as sim

START = 1800000000                   # 15 January 2027, 08:00 UTC
DAY = 86400000
DAYS = 90
MINUTE = 60000

seed = 20270115


def chance(n):
    """A number from 0 to n - 1, the same ones in every run."""
    global seed
    seed = seed * 1103515245 + 12345 & 0x7FFFFFFF
    return (seed >> 8) % n


def rain():
    """When the bucket tips, in ms: showers on two days in three, and one cloudburst."""
    tips = []
    for day in range(DAYS):
        if chance(3):
            at = day * DAY + chance(20 * 60) * MINUTE
            for _ in range(1 + chance(20)):
                at += 20000 + chance(15) * MINUTE
                tips.append(at)
    at = 50 * DAY + 12345678
    for _ in range(200):                             # one tip every three seconds
        at += 3000
        tips.append(at)
    tips.sort()
    apart = [tips[0]]
    for tip in tips[1:]:
        if tip - apart[-1] >= 1000 and tip < DAYS * DAY:
            apart.append(tip)
    return apart


pico = sim.Pico(START)
fell = rain()
for tip in fell:                                     # each tip closes the switch three times
    pico.tips.extend((tip, tip + 4, tip + 60))

# No Wi-Fi for three days; the router is off for six hours after the power cut of day 40;
# no internet (so no clock) for a day after the cut of day 60.
pico.network = lambda ms: not (10 * DAY < ms < 13 * DAY or 40 * DAY < ms < 40 * DAY + DAY // 4)
pico.internet = lambda ms: not 60 * DAY < ms < 61 * DAY
cuts = sorted([40 * DAY, 60 * DAY, 50 * DAY + 12345678 + 300000]
              + [chance(DAYS) * DAY + chance(24 * 60) * MINUTE for _ in range(9)])

flash = sim.Flash(640, spend=lambda ms: pico.spend(ms, hold=True))      # 2.5 MB: a Pico 2 W
sim.mount(flash, new=True)
for name in ("leaf_logic.py", "leaf_diary.py", "leaf_hw.py", "main.py", "config.example.py"):
    with open(sim.FIRMWARE + "/" + name, "rb") as source:
        with open("/pico/" + name, "wb") as copy:
            copy.write(source.read())
flash.erases = [0] * flash.blocks

sessions = []                        # (power on, power off, the start-up's number, its lines before)
slowest = 0
memory = []
for number, cut in enumerate(cuts + [DAYS * DAY]):
    hw = sim.install(pico, MEASURE_EVERY_S=60)
    leaf = hw.Leaf("/pico/")

    def idle():
        due = min(leaf.next_measure, leaf.next_line) - (pico.ms - pico.boot_ms)
        return max(200, min(due, MINUTE))

    pico.idle = idle
    hw.time.sleep_ms = lambda ms: pico.spend(idle() if ms == 200 else ms)
    on = pico.ms
    while pico.ms < cut:
        leaf.turn()
        if len(memory) < 400:
            gc.collect()
            memory.append(gc.mem_alloc())
    assert leaf.diary.write_errors == 0, leaf.diary.problem
    slowest = max(slowest, leaf.slowest_write_ms)
    if number % 2 and cut < DAYS * DAY:              # let it fail in the middle of a write
        flash.cut_at, flash.torn = 1 + chance(4), (0.0, 0.5, None)[chance(3)]
        while not flash.dead:
            leaf.turn()
    gc.collect()
    memory.append(gc.mem_alloc())
    sessions.append((on, pico.ms, leaf.diary.boot))
    flash.power_on()
    sim.mount(flash)                                 # everything in memory is gone
    pico.powered = False
    pico.spend((2 + chance(120)) * MINUTE)
    pico.powered = True

worn = list(flash.erases)
hw = sim.install(pico)
info, lines = sim.lines_of(hw.Leaf("/pico/").log)
rows = [[cell.strip() for cell in line.split(",")] for line in lines]
assert [int(row[0]) for row in rows] == list(range(1, len(rows) + 1)), "a line is missing"

lost = told = 0
for on, off, boot in sessions:
    mine = [row for row in rows if int(row[2]) == boot]
    assert mine, "a start-up left no line"
    last_ms = on + int(mine[-1][3]) * 1000
    assert off - last_ms < 11 * MINUTE, (off - last_ms, "ms without a line before a power cut")
    counted = sum(int(row[4]) for row in mine)
    sure = sum(on + 5000 < tip < last_ms - 1000 for tip in fell)
    most = sum(on < tip < last_ms + 2000 for tip in fell)
    assert sure <= counted <= most, (boot, sure, counted, most)
    told += counted
    lost += sum(last_ms < tip < off for tip in fell)
    before = on
    for row in mine:                                 # and each tip in its own five minutes
        now = on + int(row[3]) * 1000
        assert abs(int(row[4]) - sum(before < tip <= now for tip in fell)) <= 1, row
        assert now - before <= 11 * MINUTE, row
        if row[1]:
            assert abs(int(row[1]) * 1000 - START * 1000 - now) < 3000, row
            assert int(row[1]) % 300 <= 2 or row is mine[0], row
        before = now
timeless = sum(not row[1] for row in rows)
assert 0 < timeless < 0.05 * len(rows), timeless
growth = memory[399] - memory[199]
assert growth < 4096, (growth, "bytes of memory lost in 200 turns")
assert slowest < 1000, (slowest, "ms for one line")
assert max(worn) < 500, (max(worn), "erases of one block: the guide says under 500")

print("%d days, %d power cuts: %d lines, none missing, %d without a time"
      % (DAYS, len(cuts), len(rows), timeless))
print("%d tips fell with the power on: %d in the diary, %d lost in the minutes before the cuts "
      "(one cut comes in the middle of a cloudburst)" % (told + lost, told, lost))
print("flash wear in %d days: %d erases, %.1f a block on average, %d at most"
      % (DAYS, sum(worn), sum(worn) / len(worn), max(worn)))
print("slowest write: %d ms (with %d ms an erase)" % (slowest, sim.ERASE_MS))

# Then nobody comes: how many lines fit before the oldest go?
unhurried = sim.install(pico)
diary = unhurried.Diary("/pico/", "ffffffff")
flash.spend = lambda ms: None
span = unhurried.Span()
first, count = diary.files[0][0], len(rows)
while diary.files[0][0] == first:
    span.add(50.0, 0.0, "ok", 5, 5)
    assert diary.add(START, 300, 0, span), diary.problem
    count += 1
for _ in range(3000):                                # and it goes on like that
    span.add(50.0, 0.0, "ok", 5, 5)
    assert diary.add(START, 300, 0, span), diary.problem
kept = diary.last - diary.files[0][0] + 1
free = os.statvfs("/pico")
print("full after %d lines (%.0f days); from then on at least %d lines (%.0f days) are kept, "
      "%d of %d blocks free" % (count, count / 288, kept, kept / 288, free[3], free[2]))
assert kept / 288 > 100 and diary.write_errors == 0
print("NINETY DAYS: PASS")
