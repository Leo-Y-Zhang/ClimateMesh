"""The leaf node's main loop: rain, depth and diary go on whatever the Wi-Fi does.

leaf_hw.py runs here under CPython with stand-ins for the Pico's modules and a
simulated clock; tests/micropython/ runs it under the real MicroPython.
"""

from __future__ import annotations

import json
import socket

import pytest

from sensors.leaf_adapter import parse_payload
from tests.leaf_fakes import (
    FakePin, FakeTimer, FakeWatchdog, FakeWLAN, echo_for, load_leaf_hw, logic,
)

MARK = 1_800_000_000                                  # a UTC time on a five-minute mark


@pytest.fixture
def hw(monkeypatch):
    return load_leaf_hw(monkeypatch)


@pytest.fixture
def leaf(hw, tmp_path):
    """The main loop over a diary in a temporary folder; the clock starts 100 s before a mark."""
    module, fakes = hw
    fakes.time.time = lambda: MARK - 100 + fakes.clock["ms"] // 1000
    module.machine.time_pulse_us = lambda pin, level, timeout: echo_for(40.0)
    return module.Leaf(str(tmp_path) + "/")


def turn_until(leaf, fakes, second, tips_at=()):
    """Run the loop up to this second of uptime; the bucket tips at the given seconds."""
    tips_at = sorted(tips_at)
    while fakes.clock["ms"] < second * 1000:
        while tips_at and fakes.clock["ms"] >= tips_at[0] * 1000:
            tips_at.pop(0)
            pin = FakePin.made[fakes.config.RAIN_PIN]
            pin.handler(pin)
        leaf.turn()


def lines_of(leaf):
    return [[cell.strip() for cell in line.split(",")]
            for line in b"".join(leaf.log(0)[1]).decode().splitlines()[1:]]


# --- Without a network, and with one that comes and goes --------------------------------

def test_the_leaf_counts_and_writes_with_no_wifi_at_all(leaf, hw):
    module, fakes = hw
    FakeWLAN.in_reach = False
    turn_until(leaf, fakes, 905, tips_at=(10, 200, 310, 890))
    lines = lines_of(leaf)
    assert [line[1] for line in lines] == ["", "", ""]            # no clock, no time
    assert [int(line[3]) for line in lines] == [300, 600, 900]
    assert [int(line[4]) for line in lines] == [2, 1, 1]
    assert [line[5:7] for line in lines] == [["40.0", "10.0"]] * 3
    assert int(lines[0][8]) > 500 and lines[0][7] == lines[0][8]
    assert [line[9] for line in lines] == ["oo"] * 3
    assert fakes.servers == []


def test_lines_fall_on_the_clock_as_soon_as_it_is_set(leaf, hw):
    module, fakes = hw
    FakeWLAN.in_reach = False
    turn_until(leaf, fakes, 350)
    FakeWLAN.in_reach = True
    turn_until(leaf, fakes, 1010)
    times = [line[1] for line in lines_of(leaf)]
    assert times == ["", str(MARK + 300), str(MARK + 600), str(MARK + 900)]


def test_wifi_that_comes_and_goes_changes_no_line(leaf, hw):
    module, fakes = hw
    for second in range(100, 3000, 100):
        FakeWLAN.in_reach = second % 300 != 0
        turn_until(leaf, fakes, second, tips_at=(second - 50,))
    lines = lines_of(leaf)
    late = [int(line[1]) - (MARK + 300 * i) for i, line in enumerate(lines)]
    assert len(lines) == 10 and set(late) <= {0, 1}               # one turn of the loop at most
    assert sum(int(line[4]) for line in lines) == 28
    assert len(fakes.servers) > 5 and all(server.closed for server in fakes.servers[:-1])


def test_no_clock_server_leaves_the_lines_without_a_time(leaf, hw):
    module, fakes = hw

    def no_reply():
        raise OSError("timed out")

    fakes.ntptime.settime = no_reply
    turn_until(leaf, fakes, 305)
    assert [line[1] for line in lines_of(leaf)] == [""]
    fakes.ntptime.settime = lambda: None               # it is asked again every ten minutes
    turn_until(leaf, fakes, 1010)
    assert [line[1] for line in lines_of(leaf)][-1] == str(MARK + 900)


@pytest.mark.parametrize("answers, asked", [(True, 2), (False, 25 * 6)])
def test_the_time_is_asked_for_daily_and_every_ten_minutes_until_it_is_told(leaf, hw, answers,
                                                                            asked):
    module, fakes = hw
    fakes.config.MEASURE_EVERY_S = 60
    times = []

    def settime():
        times.append(fakes.clock["ms"])
        if not answers:
            raise OSError("timed out")

    fakes.ntptime.settime = settime
    turn_until(leaf, fakes, 5)
    fakes.servers[-1].wait_ms = 5000                              # the same day in fewer turns
    turn_until(leaf, fakes, 25 * 3600)
    assert abs(len(times) - asked) <= 2


def test_a_lost_network_is_joined_again_at_once_and_then_with_patience(hw, capsys):
    module, fakes = hw
    wifi = module.Wifi()
    joins = []
    connect = wifi.wlan.connect
    wifi.wlan.connect = lambda *names: joins.append(second) or connect(*names)
    for second in range(600):
        wifi.step(second * 1000)
    assert joins == [0] and capsys.readouterr().out.count("Ready:") == 1
    FakeWLAN.in_reach = False
    for second in range(600, 1200):
        wifi.step(second * 1000)
    assert joins[:5] == [0, 600, 625, 655, 690]       # 20 s for each try, then 5, 10, 15 ... s
    assert max(b - a for a, b in zip(joins[1:], joins[2:])) <= 80
    assert wifi.wlan.calls[0] == ("active", True)
    assert capsys.readouterr().out.count("Wi-Fi lost") == 1


def test_a_radio_that_refuses_to_join_is_not_fatal(leaf, hw):
    module, fakes = hw

    def broken(ssid, password):
        raise OSError("radio")

    leaf.wifi.wlan.connect = broken
    turn_until(leaf, fakes, 305)
    assert len(lines_of(leaf)) == 1


def test_a_stuck_rain_switch_is_in_the_line(leaf, hw):
    module, fakes = hw
    FakePin.made[fakes.config.RAIN_PIN].level = 0
    turn_until(leaf, fakes, 105)
    assert lines_of(leaf)[0][9] == "os"


# --- What the network can and cannot ask for ---------------------------------------------

@pytest.mark.parametrize("request_bytes, start", [
    (b"GET /log HTTP/1.1\r\nHost: leaf\r\n\r\n", 0),
    (b"GET /log?from=1025 HTTP/1.0\r\n\r\n", 1025),
    (b"GET /log?from=000000007 HTTP/1.0\r\n\r\n", 7),
    (b"GET /log?from=999999999 HTTP/1.0\r\n\r\n", 999_999_999),
    (b"GET /log?from=1: HTTP/1.0\r\n\r\n", None),
    (b"GET /log?from=/ HTTP/1.0\r\n\r\n", None),
    (b"GET /log?from= HTTP/1.0\r\n\r\n", None),
    (b"GET /log? HTTP/1.0\r\n\r\n", None),
    (b"GET /log?from=-1 HTTP/1.0\r\n\r\n", None),
    (b"GET /log?from=1e3 HTTP/1.0\r\n\r\n", None),
    (b"GET /log?from=1&file=config.py HTTP/1.0\r\n\r\n", None),
    (b"GET /log?from=1234567890 HTTP/1.0\r\n\r\n", None),
    (b"GET /log?from=1\xb2 HTTP/1.0\r\n\r\n", None),
    (b"POST /log?from=1 HTTP/1.0\r\n\r\n", None),
    (b"GET /reading?from=1 HTTP/1.0\r\n\r\n", None),
    (b"GET /log?from=1\r\n\r\n", None),
    (b"", None),
])
def test_the_diary_is_asked_for_by_a_line_number_and_nothing_else(request_bytes, start):
    assert logic.log_start(request_bytes) == start


def ask(leaf, fakes, request):
    """What a client on the network gets for this request."""
    pico_side, hub_side = socket.socketpair()
    hub_side.sendall(request)
    fakes.servers[-1].waiting.append(pico_side)
    leaf.turn()
    response = b""
    try:
        while chunk := hub_side.recv(65536):
            response += chunk
    except ConnectionError:
        pass
    hub_side.close()
    return response


def test_the_diary_is_served_over_a_real_socket(leaf, hw):
    module, fakes = hw
    turn_until(leaf, fakes, 750, tips_at=(400,))
    head, body = ask(leaf, fakes, b"GET /log?from=2 HTTP/1.0\r\n\r\n").split(b"\r\n\r\n", 1)
    assert head.startswith(b"HTTP/1.0 200 OK") and b"Content-Type: text/plain" in head
    assert b"Content-Length: %d" % len(body) in head
    info, *lines = body.decode().splitlines()
    info = json.loads(info)
    assert [line[:6] for line in lines] == ["     2", "     3"]
    assert info["boot_id"] == module.node.boot_id and info["tips_total"] == 1
    assert info["mm_per_tip"] == 0.2794 and info["dry_distance_cm"] == 50.0
    assert info["utc"] == MARK - 100 + info["uptime_s"] and info["slowest_write_ms"] >= 0


def test_the_reading_has_no_new_fields_for_the_hub_to_refuse(leaf, hw):
    module, fakes = hw
    turn_until(leaf, fakes, 5)
    body = ask(leaf, fakes, b"GET /reading HTTP/1.1\r\n\r\n").split(b"\r\n\r\n", 1)[1]
    assert parse_payload(body)["seq"] >= 1


@pytest.mark.parametrize("path", [
    "/config.py", "/log/config.py", "/log?from=config.py", "/log?from=../config.py",
    "/log?file=config.py", "/%63onfig.py", "/log/../config.py", "/diary_0a1b2c3d/000001.txt",
    "//config.py", "/log?from=1%00config.py", "/leaf_hw.py", "/", "/log;config.py",
])
@pytest.mark.parametrize("method", ["GET", "PUT", "POST", "DELETE"])
def test_no_request_reaches_a_file(leaf, hw, method, path):
    module, fakes = hw
    fakes.config.WIFI_PASSWORD = "the-password"
    turn_until(leaf, fakes, 305)
    before = lines_of(leaf)
    answer = ask(leaf, fakes, f"{method} {path} HTTP/1.1\r\n\r\n".encode())
    assert answer.split(b" ", 2)[1] in (b"400", b"404", b"405")
    assert b"the-password" not in answer and b"WIFI" not in answer and len(answer) < 300
    assert lines_of(leaf) == before


def test_a_client_that_drips_its_question_is_dropped_after_three_seconds(leaf, hw):
    module, fakes = hw
    turn_until(leaf, fakes, 5)

    class Dripping:
        """Sends one byte every second for ever."""
        closed = False

        def settimeout(self, seconds):
            assert 0 < seconds <= 3

        def recv(self, size):
            fakes.clock["ms"] += 1000
            assert fakes.clock["ms"] < 60_000, "still listening to it"
            return b"G"

        def close(self):
            self.closed = True

    client = Dripping()
    fakes.servers[-1].waiting.append(client)
    before = fakes.clock["ms"]
    leaf.turn()
    assert client.closed and fakes.clock["ms"] - before < 4500


class SlowReader:
    """Asks for the diary, then takes 16 bytes every 1.9 seconds: never quite a timeout.

    sendall() starts the time limit again after every byte that is taken, as MicroPython's does.
    """

    def __init__(self, clock, request):
        self.clock, self.request, self.room, self.taken, self.closed = clock, request, 6400, 0, False

    def settimeout(self, seconds):
        assert seconds > 0
        self.limit = seconds

    def recv(self, size):
        data, self.request = self.request, b""
        return data

    def send(self, data):
        if not self.room:
            self.clock["ms"] += int(min(self.limit, 1.9) * 1000)
            if self.limit < 1.9:
                raise OSError("timed out")
            self.room = 16
        sent = min(self.room, len(data))
        self.room -= sent
        self.taken += sent
        return sent

    def sendall(self, data):
        while data:
            data = data[self.send(data):]

    def close(self):
        self.closed = True


def test_a_client_that_reads_slowly_is_dropped_after_ten_seconds(leaf, hw):
    module, fakes = hw
    span = module.Span()
    for _ in range(256):
        assert leaf.diary.add(MARK, 300, 0, span)
    turn_until(leaf, fakes, 5)
    client = SlowReader(fakes.clock, b"GET /log?from=1 HTTP/1.0\r\n\r\n")
    fakes.servers[-1].waiting.append(client)
    before = fakes.clock["ms"]
    leaf.turn()
    assert client.closed and client.taken > 6400
    assert fakes.clock["ms"] - before <= 11_000


def test_slow_clients_one_after_another_cost_no_line_and_no_tip(leaf, hw):
    module, fakes = hw
    pin = FakePin.made[fakes.config.RAIN_PIN]
    span, made, longest = module.Span(), 0, 0
    for _ in range(256):
        assert leaf.diary.add(MARK, 300, 0, span)
    while fakes.clock["ms"] < 3_720_000:
        if fakes.servers and not fakes.servers[-1].waiting:
            fakes.servers[-1].waiting.append(
                SlowReader(fakes.clock, b"GET /log?from=1 HTTP/1.0\r\n\r\n"))
        before = fakes.clock["ms"]
        leaf.turn()
        longest = max(longest, fakes.clock["ms"] - before)
        if fakes.clock["ms"] < 3_600_000 and fakes.clock["ms"] // 60_000 != before // 60_000:
            pin.handler(pin)
            made += 1
    lines = lines_of(leaf)
    start, tips = 0, 0
    while part := b"".join(leaf.log(start)[1]).decode().splitlines()[1:]:
        tips += sum(int(line.split(",")[4]) for line in part)
        start = int(part[-1].split(",")[0]) + 1
    assert start - 1 - 256 >= 12 and len(lines) == 256
    assert (tips, made > 50) == (made, True) and longest < 15_000


# --- The watchdog --------------------------------------------------------------------

def test_the_watchdog_is_fed_only_while_the_loop_turns(hw):
    module, fakes = hw
    guard = module.Guard()
    (timer,), (dog,) = FakeTimer.made, FakeWatchdog.made
    assert dog.timeout == 8000 and timer.period <= 2000
    for _ in range(3):
        fakes.clock["ms"] += 100_000
        guard.alive()
        timer.callback(timer)
    assert dog.fed == 3
    fakes.clock["ms"] += 119_000
    timer.callback(timer)
    assert dog.fed == 4                               # slow is not yet dead
    fakes.clock["ms"] += 2000
    timer.callback(timer)
    assert dog.fed == 4


def test_the_running_loop_keeps_the_watchdog_fed(hw, monkeypatch, tmp_path):
    module, fakes = hw
    leaf = module.Leaf(str(tmp_path) + "/")
    turn, unfed = leaf.turn, []

    def watched():
        turn()
        (timer,), (dog,) = FakeTimer.made, FakeWatchdog.made
        before = dog.fed
        timer.callback(timer)
        if dog.fed == before:
            unfed.append(fakes.clock["ms"])
        if fakes.clock["ms"] > 600_000:
            raise KeyboardInterrupt

    leaf.turn = watched
    monkeypatch.setattr(module, "Leaf", lambda: leaf)
    with pytest.raises(KeyboardInterrupt):
        module.run()
    assert unfed == []


@pytest.mark.parametrize("board, register", [
    ("Raspberry Pi Pico 2 W with RP2350", 0x400DB000),
    ("Raspberry Pi Pico W with RP2040", 0x4005B000),
])
def test_ctrl_c_switches_the_watchdog_off(hw, monkeypatch, board, register):
    module, fakes = hw
    module.node.board = board

    class Stopped:
        turns = 0

        def turn(self):
            self.turns += 1
            if self.turns == 3:
                raise KeyboardInterrupt

    monkeypatch.setattr(module, "Leaf", Stopped)
    with pytest.raises(KeyboardInterrupt):
        module.run()
    assert fakes.registers == {register: 1 << 30} and FakeTimer.made[0].stopped
