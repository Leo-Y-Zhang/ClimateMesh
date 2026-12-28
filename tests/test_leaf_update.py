"""The one command that updates the leaf, and its ten-minute check, without a real Pico.

The cable is a stand-in for mpremote. The check runs against the real firmware
loop on a simulated clock: ten minutes pass in a moment.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import types

import pytest

from scripts import leaf_collect, leaf_update
from tests.leaf_fakes import FIRMWARE, FakePin, echo_for, load_leaf_hw, logic

MARK = 1_800_000_000


class Pico:
    """mpremote's answers for a Pico with these files; remembers every command."""

    def __init__(self, files):
        self.files, self.commands, self.breaks = dict(files), [], None

    def run(self, command, **_):
        words = command[command.index("mpremote") + 1:]
        assert words[:2] == ["connect", "COM3"]
        words = words[2:]
        self.commands.append(words)
        good, said = self.answer(words)
        return types.SimpleNamespace(returncode=0 if good else 1, stdout=said, stderr="")

    def answer(self, words):
        if words[0] == "reset":
            return True, ""
        if words[0] == "exec":
            compile(words[1], "edge_test", "exec")
            return True, "EDGES 60 60 97"
        action, *paths = words[1:]
        if action == "ls":
            return True, "ls :\n" + "\n".join(f"  123 {name}" for name in self.files)
        name = paths[-1].lstrip(":")
        if action == "sha256sum":
            if name not in self.files:
                return False, "No such file"
            return True, f"sha256sum :{name}\n{hashlib.sha256(self.files[name]).hexdigest()}"
        assert action == "cp" and paths[-1].startswith(":")
        with open(paths[0], "rb") as file:
            self.files[name] = file.read()
        if name == self.breaks:
            self.files[name] = self.files[name][:100]
        return True, ""


OLD = {"config.py": b"the operator's own", "leaf_logic.py": b"old", "leaf_hw.py": b"old",
       "main.py": (FIRMWARE / "main.py").read_bytes()}


def install(pico):
    said = []
    return leaf_update.install(leaf_update.Cable("COM3", run=pico.run), say=said.append), said


def test_only_changed_files_are_copied_and_config_is_never_touched():
    pico = Pico(OLD)
    problem, said = install(pico)
    assert problem is None
    copies = [words[-1] for words in pico.commands if words[:2] == ["fs", "cp"]]
    assert copies == [":leaf_logic.py", ":leaf_diary.py", ":leaf_hw.py"]       # the loop last
    assert pico.files["config.py"] == OLD["config.py"]
    assert not any("config" in word for words in pico.commands for word in words)
    assert pico.commands[-1] == ["reset"]
    for name in leaf_update.FILES:
        assert pico.files[name] == (FIRMWARE / name).read_bytes()
    assert "60 of 60 test signals" in "\n".join(said)
    install(pico)
    assert [w[-1] for w in pico.commands if w[:2] == ["fs", "cp"]] == copies   # nothing twice


def test_every_firmware_file_but_the_settings_is_in_the_update():
    names = {path.name for path in FIRMWARE.glob("*.py")}
    assert names - set(leaf_update.FILES) <= {"config.example.py", "config.py"}
    assert leaf_update.FILES[-1] == "leaf_hw.py"


def test_a_file_that_arrives_broken_is_said_and_the_leaf_is_not_restarted():
    pico = Pico(OLD)
    pico.breaks = "leaf_diary.py"
    problem, _ = install(pico)
    assert "leaf_diary.py did not arrive whole" in problem
    assert ["reset"] not in pico.commands and pico.files["leaf_hw.py"] == b"old"


def test_a_pico_without_settings_is_left_alone():
    pico = Pico({"main.py": b"x"})
    assert "has no config.py" in install(pico)[0]
    assert pico.commands == [["fs", "ls", ":"]]


def test_no_pico_on_the_cable():
    def nothing(command, **_):
        return types.SimpleNamespace(returncode=1, stdout="", stderr="mpremote: no device found")

    problem = leaf_update.install(leaf_update.Cable(run=nothing), say=print)
    assert "no Pico was found" in problem and "no device found" in problem

    def hangs(command, timeout, **_):
        raise subprocess.TimeoutExpired(command, timeout)

    assert "no answer" in leaf_update.install(leaf_update.Cable(run=hangs), say=print)


# --- The ten-minute check ---------------------------------------------------------------------

@pytest.fixture
def world(monkeypatch, tmp_path):
    """The firmware's own loop behind the check's questions, on a simulated clock."""
    module, fakes = load_leaf_hw(monkeypatch)
    fakes.time.time = lambda: MARK - 100 + fakes.clock["ms"] // 1000
    module.machine.time_pulse_us = lambda pin, level, timeout: echo_for(40.0)
    world = types.SimpleNamespace(module=module, fakes=fakes, said=[], away=False, open_files=False,
                                  asked=0, lose=0,
                                  leaf=module.Leaf(str(tmp_path) + "/"), at={}, start=0.0)

    def ask(address, path, timeout=5.0):
        world.asked += 1
        if world.away or world.lose and world.asked % world.lose == 0:
            raise leaf_collect.LeafAway("timed out")
        request = f"GET {path} HTTP/1.0\r\n\r\n".encode()
        start = logic.log_start(request)
        if start is not None:
            return 200, b"".join(world.leaf.log(start)[1])
        if path == "/reading":
            return 200, json.dumps(module.node.payload(world.leaf.uptime.ms())).encode()
        return (200, b"") if world.open_files else (logic.route(request), b"{}")

    def sleep(seconds):
        end = fakes.clock["ms"] + seconds * 1000
        while fakes.clock["ms"] < end:
            for second in [s for s in world.at if fakes.clock["ms"] >= s * 1000]:
                world.at.pop(second)()
            world.leaf.turn()

    monkeypatch.setattr(leaf_collect, "ask", ask)
    world.leaf.turn()
    world.sleep = sleep
    world.check = lambda tips=0: leaf_update.check(
        "leaf", tips, say=world.said.append, sleep=sleep, clock=lambda: fakes.clock["ms"] / 1000)
    return world


def tip(world):
    pin = FakePin.made[world.fakes.config.RAIN_PIN]
    pin.handler(pin)


def test_a_healthy_leaf_passes_within_eleven_minutes(world):
    world.at = {20: lambda: tip(world), 150: lambda: tip(world), 395: lambda: tip(world)}
    assert world.check() == []
    assert world.fakes.clock["ms"] < 11 * 60_000
    said = " ".join(world.said)
    assert "2 new lines; distance 40.0 cm, depth 10.0 cm, 3 tips" in said
    assert "the firmware's own count of real tips was not checked" in said


@pytest.mark.parametrize("made, asked, good", [(20, 20, True), (19, 20, False), (21, 20, False),
                                               (0, 20, False)])
def test_tips_made_by_hand_must_all_be_counted_and_no_more(world, made, asked, good):
    tip(world)                                        # one from before does not count
    world.leaf.turn()
    world.at = {30 + 2 * i: lambda: tip(world) for i in range(made)}
    wrong = world.check(asked)
    said = " ".join(world.said)
    assert (wrong == []) is good and "exactly 20 times" in said
    if good:
        assert "20 tips by hand, 20 counted by the leaf" in said
        assert "was not checked" not in said
    else:
        assert f"asked for 20 tips and the leaf counted {made}" in wrong[0]


def restart(world):
    world.module.node.boot_id = "ffffffff"


def no_clock(world):
    def no_reply():
        raise OSError("timed out")
    world.fakes.ntptime.settime = no_reply
    world.leaf.clock_set, world.leaf.next_clock = False, 0


def deaf(world):
    world.module.machine.time_pulse_us = lambda pin, level, timeout: -2


def stuck(world):
    FakePin.made[world.fakes.config.RAIN_PIN].level = 0


def full(world):
    def refuse(*_):
        raise OSError(28, "no space")
    world.leaf.diary._append = refuse


def forgets(world):
    def forgetful(utc, uptime_s, tips_total, span, add=world.leaf.diary.add):
        return add(utc, uptime_s, 0, span)
    world.leaf.diary.add = forgetful
    for second in (20, 30, 40):
        world.at[second] = lambda: tip(world)


def talkative(world):
    world.open_files = True


def weak(world):
    world.lose = 5                                    # every fifth question is lost


def off_the_marks(world):
    world.module.seconds_to_next_line = lambda utc: 290


def half_deaf(world):
    pings = []

    def pulse(pin, level, timeout):
        pings.append(1)
        return echo_for(40.0) if len(pings) // 5 % 5 < 2 else -1
    world.module.machine.time_pulse_us = pulse


def one_bad_line(world):
    def refuse(*words, add=world.leaf.diary.add, calls=[]):
        calls.append(1)
        world.leaf.diary.write_errors += len(calls) == 1
        return add(*words)
    world.leaf.diary.add = refuse


@pytest.mark.parametrize("fault, said", [
    (restart, "restarted by itself"), (no_clock, "the clock is not set"),
    (deaf, "hears nothing most of the time (no_signal)"), (stuck, "stuck closed"),
    (full, "only 0 new lines"), (forgets, "tips were counted but 0 are in the diary"),
    (talkative, "must not give out its files"), (weak, "the Wi-Fi is weak there (-58 dBm"),
    (off_the_marks, "not on the five-minute marks"), (half_deaf, "hears nothing most of the time"),
    (one_bad_line, "1 lines could not be written")])
def test_the_check_says_what_is_wrong(world, fault, said):
    world.at = {30: lambda: fault(world)} if fault is restart else {}
    if fault is not restart:
        fault(world)
    assert said in " ".join(world.check())


def test_a_leaf_with_a_long_diary_passes_too(world):
    span = world.module.Span()
    for _ in range(700):
        assert world.leaf.diary.add(MARK - 90_000, 300, 0, span)
    world.at = {40 + i: lambda: tip(world) for i in range(0, 40, 2)}
    assert world.check(20) == []
    assert "700 lines so far" in world.said[0]


@pytest.mark.parametrize("every", [23, 24, 25, 26, 27, 28, 29])
def test_a_question_lost_now_and_then_is_no_fault(world, every):
    world.lose = every
    assert world.check() == []


def test_a_leaf_that_never_answers(world):
    world.away = True
    (problem,) = world.check()
    assert "no answer from leaf for three minutes" in problem


def test_an_old_leaf_without_a_diary_is_said(world, monkeypatch):
    monkeypatch.setattr(leaf_collect, "ask", lambda *_, **__: (404, b"{}"))
    (problem,) = world.check()
    assert "keeps no diary yet" in problem


# --- The second look, and the whole command ----------------------------------------------------

class RunningCable:
    """mpremote on the running leaf of ``world``: Ctrl-C, twenty seconds, then a restart."""

    def __init__(self, world, watchdog_off=True, comes_back=True):
        self.world, self.watchdog_off, self.comes_back = world, watchdog_off, comes_back
        self.commands = []

    def __call__(self, *words):
        self.commands.append(words[0])
        node = self.world.module.node
        if words[0] == "exec":
            compile(words[1], "stay_test", "exec")
            assert "config" not in words[1]
            self.world.fakes.clock["ms"] += 20_000
            if self.watchdog_off:
                return True, "STAYED"
            node.boot_id = "11111111"
            return False, "mpremote: the device disconnected"
        assert words == ("reset",)
        node.boot_id = "22222222"
        self.world.away = not self.comes_back
        return True, ""


def look(world, cable):
    return leaf_update.second_look(cable, "leaf", say=world.said.append, sleep=world.sleep,
                                   clock=lambda: world.fakes.clock["ms"] / 1000)


def test_the_second_look_sees_that_ctrl_c_stops_the_watchdog(world):
    cable = RunningCable(world)
    assert look(world, cable) == []
    assert cable.commands == ["exec", "reset"] and "stays up" in world.said[-1]


def test_the_second_look_sees_a_watchdog_that_goes_on(world):
    cable = RunningCable(world, watchdog_off=False)
    (problem,) = look(world, cable)
    assert "Ctrl-C does not switch the watchdog off" in problem and cable.commands[-1] == "reset"


def test_the_second_look_says_when_the_leaf_does_not_come_back(world):
    (problem,) = look(world, RunningCable(world, comes_back=False))
    assert "did not come back" in problem


@pytest.mark.parametrize("words, wrong, looked, last", [
    ([], [], True, "PASS"),
    (["--tips", "0"], [], True, "PASS"),
    (["--tips", "20"], [], True, "PASS"),
    (["--check-only"], [], False, "PASS"),
    ([], ["the clock is not set"], False, "WRONG: the clock is not set."),
])
def test_the_whole_command(monkeypatch, capsys, words, wrong, looked, last):
    done = []
    monkeypatch.setattr(leaf_update, "install", lambda cable: done.append("install"))
    monkeypatch.setattr(leaf_update, "check",
                        lambda address, tips: done.append(("check", tips)) or list(wrong))
    monkeypatch.setattr(leaf_update, "second_look", lambda cable, address: done.append("look") or [])
    code = leaf_update.main(["--address", "192.168.1.50", *words])
    assert code == (1 if wrong else 0)
    assert capsys.readouterr().out.splitlines()[-1] == last
    assert ("look" in done) is looked and ("install" in done) is ("--check-only" not in words)
    assert ("check", 20 if "20" in words else 0) in done
