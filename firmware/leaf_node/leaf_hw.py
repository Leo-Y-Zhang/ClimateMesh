"""Hardware layer of the Climate Mesh leaf node (MicroPython, Pico W or Pico 2 W).

It reads the ultrasonic sensor and the rain gauge, joins Wi-Fi, sets the clock
when it can, and answers GET /reading on port 80 with the latest reading as
JSON. The arithmetic lives in leaf_logic.py and the settings in config.py.
main.py calls run() at power-on.
"""

import binascii
import gc
import os
import socket
import time

import machine
import network
import ntptime

from leaf_logic import LeafNode, london_day, respond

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


def join_wifi():
    """Connect to the Wi-Fi network in config.py, trying until it works."""
    wlan = network.WLAN()                             # the station (client) interface
    wlan.active(True)
    wlan.config(pm=wlan.PM_NONE)                      # no power saving: answer the hub at once
    attempt = 0
    while not wlan.isconnected():
        attempt += 1
        print("Joining Wi-Fi %r, attempt %d" % (config.WIFI_SSID, attempt))
        wlan.connect(config.WIFI_SSID, config.WIFI_PASSWORD)
        for _ in range(20):
            if wlan.isconnected():
                break
            led.toggle()                              # slow blink while joining
            time.sleep(1)
        else:
            status = wlan.status()
            print("  not connected yet:", WIFI_PROBLEMS.get(status, "status %d" % status))
            wlan.disconnect()
            time.sleep(min(60, 5 * attempt))
    led.off()
    return wlan


def sync_clock():
    """Set the clock to UTC from the internet. Returns True if that worked."""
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


def serve(conn, uptime_ms):
    """Answer one HTTP request, then hang up. The LED is lit while it does."""
    led.on()
    try:
        conn.settimeout(2)
        request = b""
        while b"\r\n\r\n" not in request and len(request) < 2048:
            chunk = conn.recv(512)
            if not chunk:
                break
            request += chunk
        conn.sendall(respond(request, lambda: node.payload(uptime_ms)))
    except OSError:
        pass                                          # the client went away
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


def run():
    print("Climate Mesh leaf node on", node.board)
    network.country(config.COUNTRY)
    network.hostname(config.HOSTNAME)
    wlan = join_wifi()
    clock_set = sync_clock()
    server = listen()
    uptime = Uptime()
    now = uptime.ms()
    node.tick(now, today(clock_set, now), rain.value())
    node.measure(read_echoes(), uptime.ms(), "ntp" if clock_set else "unset", signal(wlan))
    print("Ready: http://%s/reading" % wlan.ipconfig("addr4")[0])
    next_measure = now + config.MEASURE_EVERY_S * 1000
    next_clock = now + (86400000 if clock_set else 600000)
    while True:
        now = uptime.ms()
        node.tick(now, today(clock_set, now), rain.value())
        if now >= next_measure:
            node.measure(read_echoes(), uptime.ms(), "ntp" if clock_set else "unset",
                         signal(wlan))
            next_measure = now + config.MEASURE_EVERY_S * 1000
            gc.collect()
        if now >= next_clock:                         # retry every 10 min, then daily
            clock_set = sync_clock() or clock_set
            next_clock = now + (86400000 if clock_set else 600000)
        if not wlan.isconnected():
            print("Wi-Fi lost: reconnecting")
            server.close()
            wlan = join_wifi()
            server = listen()
        try:
            conn, _ = server.accept()
        except OSError:
            continue                                  # nobody asked this time round
        serve(conn, uptime.ms())
