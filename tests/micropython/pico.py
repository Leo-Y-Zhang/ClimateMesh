"""A simulated Pico for the real MicroPython (unix build): flash chip, clock, pins and Wi-Fi.

The firmware files, MicroPython itself and its file system (littlefs, with the
settings the Pico uses) are the real ones. The flash chip, the pins, the radio
and the passing of time are stand-ins: this proves the code, not the electronics.
"""

import os
import sys

import vfs

FIRMWARE = "../../firmware/leaf_node"
BLOCK = 4096
PAGE = 256
ERASE_MS, PAGE_MS = 45, 1            # typical for the Pico's flash chip


class Flash:
    """A NOR flash chip: erasing sets a 4 KB block to ones, programming only clears bits.

    ``cut_at`` counts down over erases and programs. At zero the power fails:
    that step is done by the share ``torn`` (or fills with rubbish when torn is
    None), and everything after it is lost until power_on().
    """

    def __init__(self, blocks=640, spend=lambda ms: None):
        self.blocks, self.spend = blocks, spend
        self.data = bytearray(blocks * BLOCK)
        self.erases = [0] * blocks
        self.steps = 0
        self.power_on()
        for block in range(blocks):
            self.data[block * BLOCK:(block + 1) * BLOCK] = b"\xff" * BLOCK

    def power_on(self):
        self.dead, self.cut_at, self.torn = False, None, 0.0

    def _change(self, start, new):
        if self.dead:
            return
        self.steps += 1
        if self.cut_at is not None:
            self.cut_at -= 1
            if self.cut_at <= 0:
                self.dead = True
                if self.torn is None:
                    new = bytes((37 * i + 11) & 255 & new[i] for i in range(len(new)))
                else:
                    new = new[:int(len(new) * self.torn)]
        self.data[start:start + len(new)] = new

    def readblocks(self, block, buffer, offset=0):
        start = block * BLOCK + offset
        buffer[:] = memoryview(self.data)[start:start + len(buffer)]

    def writeblocks(self, block, buffer, offset=0):
        start = block * BLOCK + offset
        old = self.data[start:start + len(buffer)]
        new = bytes(buffer)
        if old != b"\xff" * len(new):
            new = bytes(a & b for a, b in zip(old, new))
        self._change(start, new)
        self.spend(PAGE_MS * len(new) // PAGE)

    def ioctl(self, op, block):
        if op == 4:
            return self.blocks
        if op == 5:
            return BLOCK
        if op == 6:
            self.erases[block] += 1
            self._change(block * BLOCK, b"\xff" * BLOCK)
            self.spend(ERASE_MS)
            return 0


def mount(flash, new=False):
    """The file system as MicroPython's own _boot.py mounts it, at /pico."""
    unmount()
    if new:
        vfs.VfsLfs2.mkfs(flash, progsize=PAGE)
    vfs.mount(vfs.VfsLfs2(flash, progsize=PAGE), "/pico")


def unmount():
    try:
        vfs.umount("/pico")
    except OSError:
        pass


# --- The rest of the Pico -------------------------------------------------------------

class Restarted(Exception):
    """The watchdog was not fed for 8 seconds."""


class Pico:
    """The clock, the pins and the radio that leaf_hw.py sees."""

    def __init__(self, start_utc):
        self.start_utc = start_utc
        self.ms = 0                  # since the beginning; the ticks start again at each boot
        self.boot_ms = 0
        self.tips = []               # when the bucket tips, in ms, in order
        self.next_tip = 0
        self.rain_handler = None
        self.network = lambda ms: True
        self.internet = lambda ms: True
        self.distance_us = 2300
        self.powered = True
        self.watch = False           # simulate the watchdog and its timer too (slow)
        self.timer = None            # the timer's callback
        self.fed = None              # when the watchdog was last fed; None: it is not running

    def spend(self, ms, hold=False):
        """Time passes. With ``hold`` the interrupts wait until the end, as during a flash write."""
        while self.watch and ms > 1000:                  # the timer calls every second
            self.spend(1000, hold)
            ms -= 1000
        end = self.ms + int(ms)
        while self.next_tip < len(self.tips) and self.tips[self.next_tip] <= end:
            if not hold:
                self.ms = max(self.ms, self.tips[self.next_tip])
            self.next_tip += 1
            if hold:
                self.ms = end
            if self.rain_handler and self.powered:
                self.rain_handler(None)
        self.ms = end
        if self.watch and self.fed is not None:
            if self.ms - self.fed > 8000:
                self.fed = self.timer = None
                raise Restarted
            if self.timer and not hold:
                self.timer(None)

    def ticks_ms(self):
        return (self.ms - self.boot_ms) & 0x3FFFFFFF

    def ticks_diff(self, a, b):
        return ((a - b + 0x20000000) & 0x3FFFFFFF) - 0x20000000


class Bag:
    """An object with whatever attributes it is given, in place of a module."""

    def __init__(self, **things):
        for name, thing in things.items():
            setattr(self, name, thing)


def install(pico, **settings):
    """Put stand-ins in place of the Pico's modules and return a freshly started leaf_hw."""

    class Pin:
        OUT, IN, PULL_UP, IRQ_FALLING = 1, 0, 2, 4

        def __init__(self, number, mode=None, pull=None, value=None):
            self.number, self.level = number, 1

        def value(self, level=None):
            if level is None:
                return self.level
            self.level = level

        def on(self):
            pass

        off = on

        def irq(self, handler, trigger):
            pico.rain_handler = handler

    class WLAN:
        PM_NONE = 0

        def __init__(self):
            self.tried = False

        def active(self, on):
            pass

        def config(self, pm):
            pass

        def connect(self, name, password):
            self.tried = True

        def disconnect(self):
            self.tried = False

        def isconnected(self):
            return self.tried and pico.network(pico.ms)

        def status(self, what=None):
            return -60

        def ipconfig(self, what):
            return ("192.168.1.50", "255.255.255.0")

    class Timer:
        PERIODIC = 1

        def __init__(self, mode, period, callback):
            pico.timer = callback

        def deinit(self):
            pico.timer = None

    class Watchdog:
        def __init__(self, timeout):
            assert timeout == 8000
            pico.fed = pico.ms

        def feed(self):
            pico.fed = pico.ms

    class Os:
        """MicroPython's os with the Pico's uname()."""

        def uname(self):
            return Bag(machine="simulated Pico 2 W with RP2350")

        def __getattr__(self, name):
            return getattr(os, name)

    def settime():
        if not pico.internet(pico.ms):
            raise OSError(-2)

    def pulse(pin, level, timeout):
        pico.spend(3)
        return pico.distance_us

    import time as real_time
    names = {}
    with open(FIRMWARE + "/config.example.py") as file:
        exec(file.read(), names)
    names.update(settings)
    stand_ins = {
        "machine": Bag(Pin=Pin, Timer=Timer, WDT=Watchdog, mem32={}, time_pulse_us=pulse),
        "network": Bag(WLAN=WLAN, STAT_WRONG_PASSWORD=-3, STAT_NO_AP_FOUND=-2,
                       STAT_CONNECT_FAIL=-1, country=lambda code: None,
                       hostname=lambda name: None),
        "ntptime": Bag(settime=settime),
        "time": Bag(ticks_ms=pico.ticks_ms, ticks_diff=pico.ticks_diff, sleep_us=lambda us: None,
                    sleep_ms=pico.spend, sleep=lambda s: pico.spend(s * 1000),
                    time=lambda: pico.start_utc + pico.ms // 1000, gmtime=real_time.gmtime),
        "config": Bag(**{k: v for k, v in names.items() if k.isupper()}),
        "os": Os(),
    }
    for name in ("leaf_hw", "leaf_diary", "leaf_logic"):
        sys.modules.pop(name, None)
    sys.modules.update(stand_ins)
    if FIRMWARE not in sys.path:
        sys.path.insert(0, FIRMWARE)
    pico.boot_ms = pico.ms
    import leaf_hw

    class Server:
        """Nobody asks: accept() waits its 200 ms, or as long as nothing is due."""

        def accept(self):
            pico.spend(pico.idle())
            raise OSError(110)

        def close(self):
            pass

    leaf_hw.listen = Server
    for name in stand_ins:
        sys.modules.pop(name)
    return leaf_hw


def lines_of(log):
    """Every line of the diary, portion by portion, as GET /log gives them."""
    import json
    lines, start = [], 0
    while True:
        size, parts = log(start)
        body = b"".join(parts)
        assert len(body) == size, "Content-Length is wrong"
        head, _, rest = body.partition(b"\n")
        info = json.loads(head)
        assert len(rest) == info["lines"] * 64
        if not info["lines"]:
            return info, lines
        lines.extend(rest[i:i + 63].decode() for i in range(0, len(rest), 64))
        start = info["from"] + info["lines"]
