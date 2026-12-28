"""Hardware layer of the Climate Mesh leaf node (MicroPython, Pico W or Pico 2 W).

It reads the ultrasonic sensor and the rain gauge, writes a line in the diary
every five minutes, joins Wi-Fi and sets the clock when it can, and answers GET
/reading (the latest reading as JSON) and GET /log (the diary) on port 80. Rain,
depth and diary never wait for the Wi-Fi. The arithmetic lives in leaf_logic.py,
the diary in leaf_diary.py and the settings in config.py. main.py calls run() at
power-on.
"""

import binascii
import gc
import os
import socket
import time

import machine
import network
import ntptime

from leaf_diary import EVERY_S, Diary, Span, seconds_to_next_line
from leaf_logic import LeafNode, http_head, log_start, london_day, respond

try:
    import config
except ImportError:
    print("config.py is missing: copy config.example.py to config.py, fill it in,")
    print("then copy it to the Pico (docs/leaf_node.md).")
    raise SystemExit

if not hasattr(network, "WLAN"):
    print("This MicroPython has no Wi-Fi: flash the Pico W or Pico 2 W firmware.")
    raise SystemExit

led = machine.Pin("LED", machine.Pin.OUT)
trig = machine.Pin(config.TRIG_PIN, machine.Pin.OUT, value=0)
echo = machine.Pin(config.ECHO_PIN, machine.Pin.IN)
# The reed switch joins the rain pin to GND for a moment at each tip, so the
# pin uses the internal pull-up. (Not a pull-down: those misbehave on the
# Pico 2 W's RP2350 chip, erratum E9.)
rain = machine.Pin(config.RAIN_PIN, machine.Pin.IN, machine.Pin.PULL_UP)

node = LeafNode(
    board=os.uname().machine,
    boot_id=binascii.hexlify(os.urandom(4)).decode(),
    dry_distance_cm=config.DRY_DISTANCE_CM,
    mm_per_tip=config.MM_PER_TIP,
    min_cm=config.MIN_CM,
    max_cm=config.MAX_CM,
    air_temp_c=config.AIR_TEMP_C,
    debounce_ms=config.DEBOUNCE_MS,
    ticks_diff=time.ticks_diff,
)


def on_rain_switch(pin):
    # Runs at every falling edge (the switch closing). Only this handler
    # writes the tip count, so the main loop can read it at any time.
    node.debouncer.closure(time.ticks_ms())


rain.irq(handler=on_rain_switch, trigger=machine.Pin.IRQ_FALLING)

WIFI_PROBLEMS = {
    network.STAT_WRONG_PASSWORD: "wrong password",
    network.STAT_NO_AP_FOUND: "network not found (the Pico only sees 2.4 GHz Wi-Fi)",
    network.STAT_CONNECT_FAIL: "connection failed",
}


class Uptime:
    """Milliseconds since power-on. time.ticks_ms() wraps every 12 days; this does not."""

    def __init__(self):
        self._last = time.ticks_ms()
        self._ms = 0

    def ms(self):
        now = time.ticks_ms()
        self._ms += time.ticks_diff(now, self._last)
        self._last = now
        return self._ms


def ping():
    """One ultrasonic ping: a 10 microsecond pulse on Trig, then time the Echo pulse."""
    trig.value(1)
    time.sleep_us(10)
    trig.value(0)
    return machine.time_pulse_us(echo, 1, 30000)     # -2 or -1 after 30 ms


def read_echoes():
    echoes = []
    for _ in range(config.PINGS):
        echoes.append(ping())
        time.sleep_ms(60)                             # let the last echo die away
    return echoes


class Wifi:
    """Joins the network in config.py, and joins it again whenever it is lost.

    step() looks once and never waits, so the rest goes on without a network.
    """

    def __init__(self):
        self.wlan = network.WLAN()                    # the station (client) interface
        self.wlan.active(True)
        self.wlan.config(pm=self.wlan.PM_NONE)        # no power saving: answer the hub at once
        self.online = self.trying = False
        self.attempt = 0
        self.next_step = 0

    def step(self, now):
        """One look at the network at ``now`` (ms since power-on). True while it is there."""
        if self.wlan.isconnected():
            if not self.online:
                led.off()
                print("Ready: http://%s/reading" % self.wlan.ipconfig("addr4")[0])
            self.online, self.trying, self.attempt = True, False, 0
            return True
        if self.online:
            print("Wi-Fi lost: joining again")
            self.online, self.next_step = False, now
        if now >= self.next_step:
            try:
                self._next(now)
            except OSError as error:
                print("  the radio said", repr(error))
        led.value(now // 1000 % 2 if self.trying else 0)     # slow blink while joining
        return False

    def _next(self, now):
        if self.trying:                               # 20 seconds were not enough
            self.trying = False
            self.next_step = now + min(60, 5 * self.attempt) * 1000
            status = self.wlan.status()
            print("  not connected yet:", WIFI_PROBLEMS.get(status, "status %d" % status))
            self.wlan.disconnect()
        else:
            self.trying = True
            self.next_step = now + 20000
            self.attempt += 1
            print("Joining Wi-Fi %r, attempt %d" % (config.WIFI_SSID, self.attempt))
            self.wlan.connect(config.WIFI_SSID, config.WIFI_PASSWORD)


def sync_clock():
    """Set the clock to UTC from the internet. Returns True if that worked.

    Without an answer this takes up to about 15 seconds (MicroPython asks two name
    servers four times each), far less than the two minutes the watchdog allows.
    """
    try:
        ntptime.settime()
        return True
    except Exception:                                 # no reply, no DNS: try again later
        return False


def today(clock_set, uptime_ms):
    """The day today's rain belongs to: London's date, or days since power-on."""
    if clock_set:
        return london_day(time.time(), time.gmtime)
    return "boot+%d" % (uptime_ms // 86400000)


def signal(wlan):
    try:
        return wlan.status("rssi")
    except Exception:
        return None


def send(conn, head, parts=()):
    """Send ``head`` and every part; give up on a client that needs over ten seconds for it all.

    Not sendall(): its time limit starts again whenever the client takes a few bytes, so a slow
    reader could hold the main loop until the watchdog restarts the leaf.
    """
    started = time.ticks_ms()
    for some in ((head,), parts):
        for part in some:
            part = memoryview(part)
            while len(part):
                left = 10000 - time.ticks_diff(time.ticks_ms(), started)
                if left <= 0:
                    raise OSError("a slow client")
                conn.settimeout(left / 1000)
                part = part[conn.send(part):]


def serve(conn, uptime_ms, log=None):
    """Answer one HTTP request, then hang up. The LED is lit while it does.

    ``log(start)`` gives the diary's lines as (size, parts). A client has three
    seconds to ask and ten to take the answer, however slowly it does either.
    """
    led.on()
    started = time.ticks_ms()
    try:
        request = b""
        while b"\r\n\r\n" not in request and len(request) < 2048:
            left = 3000 - time.ticks_diff(time.ticks_ms(), started)
            if left <= 0:
                return
            conn.settimeout(left / 1000)
            chunk = conn.recv(512)
            if not chunk:
                break
            request += chunk
        start = log_start(request) if log else None
        if start is None:
            send(conn, respond(request, lambda: node.payload(uptime_ms)))
        else:
            size, parts = log(start)
            send(conn, http_head(200, "text/plain", size), parts)
    except OSError:
        pass                                          # the client went away, or is too slow
    finally:
        conn.close()
        led.off()


def listen():
    server = socket.socket()
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(socket.getaddrinfo("0.0.0.0", 80)[0][-1])
    server.listen(2)
    server.settimeout(0.2)                            # so the loop keeps measuring
    return server


class Guard:
    """Restarts the Pico when it hangs, as nobody is there to pull the plug.

    The chip's watchdog restarts it unless it is fed every 8 seconds. A timer
    feeds it, so that a slow but working step (a name server that does not
    answer) is no reason to restart; but only while the main loop has said
    alive() in the last two minutes.
    """

    def __init__(self):
        self.alive()
        self.timer = machine.Timer(mode=machine.Timer.PERIODIC, period=1000, callback=self._feed)
        self.dog = machine.WDT(timeout=8000)

    def alive(self):
        self.seen = time.ticks_ms()

    def _feed(self, timer):
        if time.ticks_diff(time.ticks_ms(), self.seen) < 120000:
            self.dog.feed()

    def stop(self):
        """Switch the watchdog off, or copying files with mpremote would be cut off.

        MicroPython has no call for this: it clears the ENABLE bit (30) of the
        chip's WATCHDOG_CTRL register, through the address that clears bits.
        """
        base = 0x400D8000 if "RP2350" in node.board else 0x40058000
        machine.mem32[base + 0x3000] = 1 << 30
        self.timer.deinit()


class Leaf:
    """The main loop, one turn at a time. Nothing in it waits for the Wi-Fi."""

    def __init__(self, root="/"):
        self.uptime = Uptime()
        self.span = Span()
        self.diary = Diary(root, node.boot_id)
        self.wifi = Wifi()
        self.server = None
        self.clock_set = False
        self.next_measure = self.next_clock = 0
        self.next_line = EVERY_S * 1000
        self.slowest_write_ms = 0

    def turn(self):
        now = self.uptime.ms()
        node.tick(now, today(self.clock_set, now), rain.value())
        if now >= self.next_measure:
            self.next_measure = now + config.MEASURE_EVERY_S * 1000
            self.measure()
        if now >= self.next_line:
            self.write_line()
        if not self.wifi.step(now):
            if self.server:
                self.server.close()
                self.server = None
            time.sleep_ms(200)
            return
        if now >= self.next_clock:
            self.set_clock()
        try:
            if self.server is None:
                self.server = listen()
            conn, _ = self.server.accept()
        except OSError:
            return                                    # nobody asked this time round
        serve(conn, self.uptime.ms(), self.log)

    def utc(self):
        return int(time.time()) if self.clock_set else None

    def measure(self):
        seen = node.measure(read_echoes(), self.uptime.ms(), "ntp" if self.clock_set else "unset",
                            signal(self.wifi.wlan))
        health = seen["health"]
        self.span.add(seen["distance_cm"], seen["depth_cm"], health["distance"],
                      health["pings_valid"], health["pings"])
        if health["rain_switch"] != "ok":
            self.span.rain_switch_stuck = True
        gc.collect()

    def set_clock(self):
        """Ask the internet for the time: every 10 minutes until it answers, then daily."""
        if sync_clock():
            if not self.clock_set:                    # from now on, lines fall on the clock
                self.clock_set = True
                self.next_line = self.uptime.ms() + seconds_to_next_line(self.utc()) * 1000
            self.next_clock = self.uptime.ms() + 86400000
        else:
            self.next_clock = self.uptime.ms() + 600000

    def write_line(self):
        """Tips are counted by an interrupt, which waits for the flash and is not lost."""
        started = time.ticks_ms()
        if not self.diary.add(self.utc(), self.uptime.ms() // 1000, node.debouncer.tips, self.span):
            print("Diary:", self.diary.problem)
        self.slowest_write_ms = max(self.slowest_write_ms,
                                    time.ticks_diff(time.ticks_ms(), started))
        wait = seconds_to_next_line(self.utc()) if self.clock_set else EVERY_S
        self.next_line = self.uptime.ms() + wait * 1000

    def log(self, start):
        """The answer to GET /log?from=start: the diary, and what it takes to read it."""
        return self.diary.answer(start, {
            "boot_id": node.boot_id, "uptime_s": self.uptime.ms() // 1000, "utc": self.utc(),
            "tips_total": node.debouncer.tips, "mm_per_tip": node.rain.mm_per_tip,
            "dry_distance_cm": node.dry_distance_cm, "slowest_write_ms": self.slowest_write_ms})


def run():
    print("Climate Mesh leaf node on", node.board)
    network.country(config.COUNTRY)
    network.hostname(config.HOSTNAME)
    guard = Guard()
    try:
        leaf = Leaf()
        while True:
            guard.alive()
            leaf.turn()
    finally:                                          # Ctrl-C, or an error that main.py prints
        guard.stop()
