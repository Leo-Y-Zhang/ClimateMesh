"""Pure logic for the Climate Mesh leaf node.

This file runs unchanged on the Pico (MicroPython) and on a laptop (CPython),
where tests/test_leaf_firmware.py checks it. It touches no hardware: leaf_hw.py
reads the pins and the radio and passes plain numbers in here.

What it does:
  * turns ultrasonic echo times into a distance: the median of several pings,
    and no distance at all unless most of the pings agree;
  * water depth = dry baseline distance - measured distance;
  * counts rain-gauge bucket tips, ignoring switch bounce;
  * keeps the rain for the last 60 minutes and for today;
  * builds the JSON reading served at GET /reading.
"""

import json

SCHEMA = 1


# --- Distance and depth ---------------------------------------------------------

def sound_cm_per_us(air_temp_c):
    """Speed of sound in cm per microsecond (331.3 m/s at 0 C, +0.606 m/s per C)."""
    return (331.3 + 0.606 * air_temp_c) / 10000


def echo_to_cm(echo_us, air_temp_c=15.0):
    """Distance to the target. The sound travels there and back, hence the / 2."""
    return echo_us * sound_cm_per_us(air_temp_c) / 2


def median(values):
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2


def filter_distance(echoes_us, min_cm=3.0, max_cm=400.0, air_temp_c=15.0):
    """Median distance of the good pings, or None and the reason there is none.

    ``echoes_us`` are raw machine.time_pulse_us() results. -2 means the Echo
    pin never went high (the sensor did not answer: check its wires and
    power); -1 means it stayed high past the timeout (nothing reflected the
    sound within range). A ping is good when its distance is inside
    [min_cm, max_cm]. More than half the pings must be good, otherwise the
    measurement is rejected rather than guessed.

    Returns (distance_cm or None, status, number_of_good_pings), where status
    is "ok", "no_signal", "no_echo", "too_close" or "too_far".
    """
    good = []
    problems = {}
    for echo in echoes_us:
        if echo == -2:
            reason = "no_signal"
        elif echo < 0:
            reason = "no_echo"
        else:
            cm = echo_to_cm(echo, air_temp_c)
            if cm < min_cm:
                reason = "too_close"
            elif cm > max_cm:
                reason = "too_far"
            else:
                good.append(cm)
                continue
        problems[reason] = problems.get(reason, 0) + 1
    if len(good) * 2 > len(echoes_us):
        return median(good), "ok", len(good)
    if not problems:
        return None, "no_signal", 0
    return None, max(sorted(problems), key=problems.get), len(good)


def depth_cm(dry_distance_cm, distance_cm):
    """Water depth: how much nearer the surface is than the dry baseline."""
    if distance_cm is None:
        return None
    return max(0.0, dry_distance_cm - distance_cm)


# --- Rain ---------------------------------------------------------------------

def _subtract(a, b):
    return a - b


class TipDebouncer:
    """Turns rain-gauge switch closures into bucket tips.

    The rule: a closure counts as a tip only if at least ``min_gap_ms``
    (500 ms by default) have passed since the last counted tip. Anything
    sooner is the reed switch bouncing, or the magnet passing it twice during
    one tip, and is counted in ``ignored`` instead. Real tips are seconds
    apart even in a downpour, so no real rain is lost.

    ``ticks_diff`` is time.ticks_diff on the Pico, whose millisecond counter
    wraps around; plain subtraction is used everywhere else.
    """

    def __init__(self, min_gap_ms=500, ticks_diff=None):
        self.min_gap_ms = min_gap_ms
        self._diff = ticks_diff or _subtract
        self._last = None
        self.tips = 0
        self.ignored = 0

    def closure(self, now_ms):
        """Called by the pin interrupt. Returns True if this closure was a tip."""
        if self._last is not None:
            gap = self._diff(now_ms, self._last)
            # A negative gap means the counter wrapped during a dry spell of
            # several days: a new tip, not a bounce.
            if 0 <= gap < self.min_gap_ms:
                self.ignored += 1
                return False
        self._last = now_ms
        self.tips += 1
        return True


class RainCounter:
    """Rain in the last 60 minutes and today, from the running tip count.

    Tips are kept in sixty one-minute buckets, so memory stays the same
    however hard it rains. ``day`` names the current day: the London date,
    such as "2026-12-15", once the clock is set; "boot+0", "boot+1" and so on
    (each 24 hours since power-on) until then. Today's total starts again when
    the day changes, except when the clock is first set: the rain counted
    since power-on is kept then, as it is the best figure for today.
    """

    def __init__(self, mm_per_tip):
        self.mm_per_tip = mm_per_tip
        self.tips_total = 0
        self.today_tips = 0
        self.day = "boot+0"
        self._buckets = [0] * 60
        self._minute = None

    def update(self, tips_total, uptime_s, day):
        """File any tips that arrived since the last call (called often)."""
        new = max(0, tips_total - self.tips_total)
        self.tips_total = tips_total
        self._advance(uptime_s // 60)
        if day != self.day:
            clock_just_set = self.day.startswith("boot") and not day.startswith("boot")
            if not clock_just_set:
                self.today_tips = 0
            self.day = day
        self._buckets[self._minute % 60] += new
        self.today_tips += new

    def _advance(self, minute):
        """Empty the buckets of minutes that are now over an hour old."""
        if self._minute is not None:
            for m in range(self._minute + 1, min(minute, self._minute + 60) + 1):
                self._buckets[m % 60] = 0
        self._minute = minute

    def last_60min_mm(self):
        return sum(self._buckets) * self.mm_per_tip

    def today_mm(self):
        return self.today_tips * self.mm_per_tip


# --- London time ------------------------------------------------------------------

def _weekday(year, month, day):
    """0 = Monday ... 6 = Sunday, as time.gmtime() counts (Sakamoto's method)."""
    if month < 3:
        year -= 1
    sunday_first = (year + year // 4 - year // 100 + year // 400
                    + (0, 3, 2, 5, 0, 3, 5, 1, 4, 6, 2, 4)[month - 1] + day) % 7
    return (sunday_first + 6) % 7


def uk_offset_s(year, month, day, hour):
    """How far London is ahead of UTC at this UTC hour: 3600 s in summer, else 0.

    British Summer Time runs from 01:00 UTC on the last Sunday of March to
    01:00 UTC on the last Sunday of October.
    """
    if month < 3 or month > 10:
        return 0
    if 3 < month < 10:
        return 3600
    last_sunday = 31 - (_weekday(year, month, 31) + 1) % 7
    changed = day > last_sunday or (day == last_sunday and hour >= 1)
    if month == 3:
        return 3600 if changed else 0
    return 0 if changed else 3600


def london_day(utc_seconds, gmtime):
    """London's date, such as "2026-12-15", for a UTC time (gmtime = time.gmtime)."""
    t = gmtime(utc_seconds)
    local = gmtime(utc_seconds + uk_offset_s(t[0], t[1], t[2], t[3]))
    return "%04d-%02d-%02d" % (local[0], local[1], local[2])


# --- The node ---------------------------------------------------------------------

def _round(value, digits):
    return None if value is None else round(value, digits)


class LeafNode:
    """Everything the leaf knows. leaf_hw.py feeds it; payload() is what is served.

    Each measure() makes a numbered snapshot (``seq`` goes up by one every
    time), so the hub can tell a new reading from one it has already seen.
    """

    def __init__(self, board, boot_id, dry_distance_cm, mm_per_tip, min_cm=3.0,
                 max_cm=400.0, air_temp_c=15.0, debounce_ms=500, ticks_diff=None):
        self.board = board
        self.boot_id = boot_id
        self.dry_distance_cm = dry_distance_cm
        self.min_cm = min_cm
        self.max_cm = max_cm
        self.air_temp_c = air_temp_c
        self.debouncer = TipDebouncer(debounce_ms, ticks_diff)
        self.rain = RainCounter(mm_per_tip)
        self.seq = 0
        self._snapshot = None
        self._measured_ms = 0
        self._closed_since = None
        self._stuck = False

    def tick(self, uptime_ms, day, switch_level):
        """Called many times a second: file new tips and watch the rain switch."""
        self.rain.update(self.debouncer.tips, uptime_ms // 1000, day)
        if switch_level:                  # pulled up: the switch is open, as it should be
            self._closed_since = None
        elif self._closed_since is None:
            self._closed_since = uptime_ms
        # A tip closes the switch for a moment. Closed for ten seconds means
        # the two rain-gauge wires are touching each other.
        self._stuck = (self._closed_since is not None
                       and uptime_ms - self._closed_since >= 10000)

    def measure(self, echoes_us, uptime_ms, clock="unset", rssi=None):
        """Make a new numbered snapshot from one round of pings, and return it."""
        distance, status, good = filter_distance(echoes_us, self.min_cm, self.max_cm,
                                                 self.air_temp_c)
        self.seq += 1
        self._measured_ms = uptime_ms
        self._snapshot = {
            "schema": SCHEMA,
            "board": self.board,
            "boot_id": self.boot_id,
            "seq": self.seq,
            "distance_cm": _round(distance, 1),
            "depth_cm": _round(depth_cm(self.dry_distance_cm, distance), 1),
            "dry_distance_cm": self.dry_distance_cm,
            "tips_total": self.rain.tips_total,
            "mm_per_tip": self.rain.mm_per_tip,
            "rain_60min_mm": round(self.rain.last_60min_mm(), 2),
            "rain_today_mm": round(self.rain.today_mm(), 2),
            "rain_day": self.rain.day,
            "health": {
                "distance": status,
                "pings_valid": good,
                "pings": len(echoes_us),
                "rain_switch": "stuck_closed" if self._stuck else "ok",
                "bounces_ignored": self.debouncer.ignored,
                "clock": clock,
                "wifi_rssi": rssi,
            },
        }
        return self._snapshot

    def payload(self, uptime_ms):
        """The latest snapshot plus how old it is, ready for json.dumps()."""
        reading = dict(self._snapshot)
        reading["uptime_s"] = uptime_ms // 1000
        reading["age_s"] = round((uptime_ms - self._measured_ms) / 1000, 1)
        return reading


# --- HTTP ------------------------------------------------------------------------

_REASONS = {200: "OK", 400: "Bad Request", 404: "Not Found", 405: "Method Not Allowed"}


def log_start(request):
    """The line number GET /log asks for (0 if it names none); None for any other request.

    Only "/log" and "/log?from=" with one to nine digits are understood, so
    nothing a client sends is ever used as a file name.
    """
    parts = request.split(b"\r\n", 1)[0].split()
    if len(parts) != 3 or parts[0] != b"GET" or not parts[2].startswith(b"HTTP/"):
        return None
    if parts[1] == b"/log":
        return 0
    if not parts[1].startswith(b"/log?from="):
        return None
    number = parts[1][10:]
    if not 1 <= len(number) <= 9 or any(not 48 <= byte <= 57 for byte in number):
        return None
    return int(number.decode())


def route(request):
    """The HTTP status for a raw request that is not a good GET /log: 200 for GET /reading only."""
    parts = request.split(b"\r\n", 1)[0].split()
    if len(parts) != 3 or not parts[2].startswith(b"HTTP/"):
        return 400
    path = parts[1].split(b"?", 1)[0]
    if path != b"/reading" and path != b"/log":
        return 404
    if parts[0] != b"GET":
        return 405
    return 200 if path == b"/reading" else 400        # log_start() found no line number in it


def http_head(status, content_type, length):
    """The first part of an HTTP answer, up to the empty line."""
    return ("HTTP/1.0 %d %s\r\n"
            "Content-Type: %s\r\n"
            "Content-Length: %d\r\n"
            "Cache-Control: no-store\r\n"
            "Connection: close\r\n\r\n" % (status, _REASONS[status], content_type, length)).encode()


def respond(request, make_payload):
    """The whole HTTP response, as bytes, for any request that is not a good GET /log.

    ``make_payload`` is only called for GET /reading. Errors are small JSON
    objects too, so a browser shows what went wrong.
    """
    status = route(request)
    if status == 200:
        body = json.dumps(make_payload())
    else:
        body = json.dumps({"error": _REASONS[status], "try": "GET /reading or GET /log?from=1"})
    body = body.encode()
    return http_head(status, "application/json", len(body)) + body
