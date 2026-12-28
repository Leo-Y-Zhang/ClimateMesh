"""run() itself under the real MicroPython: does the watchdog leave a working leaf alone, and
does it restart one that hangs?

    docker run --rm -v "$PWD:/w:ro" -w /w/tests/micropython micropython/unix:v1.29.0 \
        -X heapsize=64m watchdog.py

The watchdog, its timer and the time are simulated (pico.py): it bites 8 seconds after the last
feeding, and the timer cannot run while the chip stands still. The real chip has not been tried.
"""

import pico as sim

HOUR = 3600000


class SlowReader:
    """Asks for the diary, then takes 16 bytes every 1.9 seconds."""

    def __init__(self):
        self.request, self.room = b"GET /log?from=1 HTTP/1.0\r\n\r\n", 2000

    def settimeout(self, seconds):
        self.limit = seconds

    def recv(self, size):
        data, self.request = self.request, b""
        return data

    def send(self, data):
        if not self.room:
            pico.spend(int(min(self.limit, 1.9) * 1000))
            if self.limit < 1.9:
                raise OSError(110)
            self.room = 16
        sent = min(self.room, len(data))
        self.room -= sent
        return sent

    def sendall(self, data):
        while data:
            data = data[self.send(data):]

    def close(self):
        pass


def start(accept=None):
    """A leaf ready for run(), on a new flash chip."""
    global pico, hw
    pico = sim.Pico(1800000000)
    pico.watch = True
    pico.idle = lambda: 200
    flash = sim.Flash(64, spend=lambda ms: pico.spend(ms, hold=True))
    sim.mount(flash, new=True)
    hw = sim.install(pico, MEASURE_EVERY_S=10)
    leaf = hw.Leaf("/pico/")
    hw.Leaf = lambda: leaf
    if accept:
        hw.listen = lambda: sim.Bag(accept=accept, close=lambda: None)
    return leaf


def a_working_leaf():
    """Six hours: the Wi-Fi goes, the time server is silent for 15 s, clients read slowly."""
    def accept():
        if pico.ms > 6 * HOUR:
            raise KeyboardInterrupt
        pico.spend(200)
        if pico.ms // 1000 % 600 < 60:               # a minute of slow readers, back to back
            slow.append(pico.ms)
            return SlowReader(), None
        raise OSError(110)

    def settime():
        pico.spend(15000)
        raise OSError(-2)

    slow = []
    leaf = start(accept)
    pico.network = lambda ms: not HOUR < ms < 2 * HOUR
    hw.ntptime.settime = settime
    try:
        hw.run()
        assert False, "run() came back"
    except KeyboardInterrupt:
        pass
    assert leaf.diary.last >= 71, leaf.diary.last
    assert hw.machine.mem32 == {0x400DB000: 1 << 30}, hw.machine.mem32
    assert pico.timer is None, "the timer still feeds the watchdog"
    print("a working leaf for 6 hours, %d slow readers, %d lines: never restarted; "
          "Ctrl-C switches the watchdog off" % (len(slow), leaf.diary.last))


def a_leaf_that_hangs(name, accept, soonest, latest):
    start(accept)
    try:
        hw.run()
        assert False, "run() came back"
    except sim.Restarted:
        pass
    after = (pico.ms - hung[0]) / 1000
    assert soonest <= after <= latest, (name, after)
    print("%s: restarted after %d s" % (name, after))


hung = [0]


def waits_for_ever():
    hung[0] = pico.ms
    while pico.ms < HOUR:
        pico.spend(200)


def chip_stands_still():
    hung[0] = pico.ms
    pico.spend(HOUR, hold=True)


a_working_leaf()
a_leaf_that_hangs("a loop that hangs", waits_for_ever, 120, 130)
a_leaf_that_hangs("a chip that stands still", chip_stands_still, 6, 9)
print("WATCHDOG: PASS")
