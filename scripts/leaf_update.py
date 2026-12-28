"""Put this version of the firmware on the leaf node, then watch it for ten minutes.

With the Pico on a USB cable that carries data:

    python -m pip install mpremote
    python scripts/leaf_update.py --address 192.168.1.50
    python scripts/leaf_update.py --address 192.168.1.50 --check-only     # no cable needed

It copies only the files that changed, with the MicroPython project's own tool
(mpremote), reads their checksums back, and restarts the leaf. It never copies,
opens or prints config.py: your Wi-Fi password and calibration stay on the Pico
as they are, and settings that config.py does not know have defaults in the code.

Then it asks the leaf over the Wi-Fi every ten seconds, for about ten minutes,
until two new lines are in its diary. The last line says PASS, or what is wrong.
With the cable it then takes a second look: it stops the program as mpremote does,
sees that the Pico stays up (the watchdog must be off then, or it would cut off
every later copy), and starts it again. The diary shows that as one short gap.

With --tips 20, tip the bucket by hand exactly 20 times when it says so: the leaf
must count 20, in its reading and in its diary. Without it the rest is checked all
the same, and it says that the firmware's own count of real tips is not.
Needs only Python itself and mpremote.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts import leaf_collect
from scripts.leaf_collect import LeafAway, NotADiary

FIRMWARE = ROOT / "firmware" / "leaf_node"
# In this order: a copy that breaks off leaves a leaf that still runs its old leaf_hw.py.
FILES = ("leaf_logic.py", "leaf_diary.py", "main.py", "leaf_hw.py")

# Runs on the Pico before the restart: do tips get lost while the flash is being written? The chip
# itself makes ten falling edges a second on GP15, where nothing is connected, while a file is
# written over and over, and the same kind of interrupt that counts the rain counts them.
EDGE_TEST = """
import machine, os, time
seen = [0]
def edge(pin):
    seen[0] += 1
pin = machine.Pin(15, machine.Pin.IN)
pin.irq(handler=edge, trigger=machine.Pin.IRQ_FALLING)
pwm = machine.PWM(pin, freq=10, duty_u16=32768)
time.sleep_ms(200)
seen[0], begin, slowest = 0, time.ticks_ms(), 0
while time.ticks_diff(time.ticks_ms(), begin) < 6000:
    at = time.ticks_ms()
    with open('edge_test.tmp', 'wb') as file:
        file.write(bytes(8192))
    slowest = max(slowest, time.ticks_diff(time.ticks_ms(), at))
spent = time.ticks_diff(time.ticks_ms(), begin)
count = seen[0]
pwm.deinit()
os.remove('edge_test.tmp')
print('EDGES', count, spent // 100, slowest)
"""


# Runs on the Pico after Ctrl-C: longer than the 8 seconds after which the watchdog would bite.
STAY_TEST = """
import time
for _ in range(20):
    time.sleep(1)
print('STAYED')
"""


# --- Over the cable --------------------------------------------------------------------

class Cable:
    """mpremote, one command at a time."""

    def __init__(self, port: str | None = None, run=subprocess.run):
        self.command = [sys.executable, "-m", "mpremote"] + (["connect", port] if port else [])
        self.run = run

    def __call__(self, *words: str) -> tuple[bool, str]:
        try:
            done = self.run([*self.command, *words], capture_output=True, text=True, timeout=120)
        except subprocess.TimeoutExpired:
            return False, "no answer for two minutes"
        return done.returncode == 0, (done.stdout + done.stderr).strip()


def digest_on_leaf(cable, name: str) -> str | None:
    good, said = cable("fs", "sha256sum", f":{name}")
    match = re.search(r"\b[0-9a-f]{64}\b", said)
    return match[0] if good and match else None


def install(cable, say=print, firmware: Path = FIRMWARE) -> str | None:
    """Copy what changed and restart the leaf. Returns what went wrong, or None."""
    good, said = cable("fs", "ls", ":")
    if not good:
        return ("no Pico was found on the USB cable. Is it a cable that carries data, is another "
                f"program using the Pico, and is mpremote installed? It said: {said[-200:]}")
    if not re.search(r"\bconfig\.py\b", said):
        return "this Pico has no config.py: set it up first (docs/leaf_node.md, step 4)"
    wanted = {name: hashlib.sha256((firmware / name).read_bytes()).hexdigest() for name in FILES}
    changed = [name for name in FILES if digest_on_leaf(cable, name) != wanted[name]]
    for name in changed:
        good, said = cable("fs", "cp", str(firmware / name), f":{name}")
        if not good or digest_on_leaf(cable, name) != wanted[name]:
            return (f"{name} did not arrive whole; run this again before you unplug the Pico. "
                    f"mpremote said: {said[-200:]}")
        say(f"  copied {name}")
    if not changed:
        say("  the leaf already has this version")
    good, said = cable("exec", EDGE_TEST)
    match = re.search(r"EDGES (\d+) (\d+) (\d+)", said)
    if match:
        seen, made, slowest = map(int, match.groups())
        say(f"  while the flash was written, {seen} of {made} test signals were counted "
            f"(slowest write of 8 KB: {slowest} ms)")
        if seen < made - 2:
            say("  so a tip that comes during a write could be missed: tell the project")
    else:
        say(f"  the test signals could not be made; nothing else depends on it ({said[-120:]})")
    good, said = cable("reset")
    return None if good else f"the leaf did not restart: pull its plug and put it back ({said[-200:]})"


# --- Over the Wi-Fi ------------------------------------------------------------------------

def read(address: str) -> dict:
    """The leaf's current reading."""
    status, body = leaf_collect.ask(address, "/reading")
    if status != 200:
        raise NotADiary(f"GET /reading was answered with HTTP {status}")
    return json.loads(body)


def status(address: str, path: str) -> int | None:
    """The HTTP status for this path; None if three questions got no answer."""
    for _ in range(3):
        try:
            return leaf_collect.ask(address, path)[0]
        except LeafAway:
            pass
    return None


def newest(address: str, info: dict, count: int) -> list[dict]:
    """The last ``count`` lines of the diary as rows (damaged ones are left out)."""
    start = max(info["first"], info["last"] - count + 1, 1)
    answer, lines = leaf_collect.fetch(address, start)
    rows = [leaf_collect.parse(raw, answer["diary"], number)
            for number, raw in enumerate(lines, answer["from"])]
    return [row for row in rows if row]


def check(address: str, tips: int = 0, say=print, clock=time.monotonic,
          sleep=time.sleep) -> list[str]:
    """Watch the leaf until it has written two lines. Returns what is wrong (nothing: PASS).

    ``tips`` is how often somebody will tip the bucket by hand meanwhile.
    """
    wrong, begin, first = [], clock(), None
    while first is None:
        try:
            first = leaf_collect.fetch(address, 0)[0]
            before = read(address)
        except LeafAway as error:
            first = None
            if clock() - begin > 180:
                return [f"no answer from {address} for three minutes ({error}): is the address "
                        "right, and is this computer on the same Wi-Fi?"]
            sleep(5)
        except (NotADiary, ValueError) as error:
            return [str(error)]
    if first["diary"] is None:
        return [f"the leaf could not open its diary: {first.get('problem')}"]
    say(f"  the leaf answers; diary {first['diary']}, {first['last']} lines so far. Now two new "
        "lines, at most eleven minutes")
    if tips:
        say(f"  NOW tip the bucket by hand exactly {tips} times, a second or more apart, within "
            "four minutes; then leave it alone")
    begin, asked, missed, blind, info, tips_before = clock(), 0, 0, 0, first, before["tips_total"]
    reading = before
    while info["last"] < first["last"] + 2 and clock() - begin < 690:
        sleep(10)
        asked += 1
        try:
            tips_before = reading["tips_total"]
            reading = read(address)
            info = leaf_collect.fetch(address, 10**9 - 1)[0]
        except (LeafAway, NotADiary, ValueError):
            missed += 1
            continue
        blind += reading["distance_cm"] is None
        if reading["boot_id"] != before["boot_id"]:
            return [f"the leaf restarted by itself after {clock() - begin:.0f} seconds: read what "
                    "it says on the cable (python -m mpremote, then Ctrl-D)"]
    if missed > asked / 10:
        wrong.append(f"{missed} of {asked} questions had no answer: the Wi-Fi is weak there "
                     f"({reading['health']['wifi_rssi']} dBm; closer to 0 is better)")
    written = info["last"] - first["last"]
    if written < 2:
        return [*wrong, f"only {written} new lines in the diary in {(clock() - begin) / 60:.0f} "
                        f"minutes ({info.get('problem') or 'no error was reported'})"]
    try:
        rows = newest(address, info, 250)
        for path in ("/leaf_hw.py", "/log?from=leaf_hw.py", "/log/../leaf_hw.py", "/"):
            if status(address, path) == 200:
                wrong.append(f"the leaf answered {path}: it must not give out its files")
    except (LeafAway, NotADiary) as error:
        return [*wrong, f"the diary could not be read: {error}"]
    new = [row for row in rows if row["line"] > first["last"]]
    if len(new) != written:
        wrong.append("a new line of the diary is damaged")
    if info["utc"] is None:
        wrong.append("the clock is not set: the Wi-Fi has no internet, or it blocks the time "
                     "service (NTP). The diary goes on, but its lines have no time")
    elif any(row["time_from"] == "node" and leaf_collect.when(row).timestamp() % 300 > 5
             for row in new[1:]):
        wrong.append("the lines are not on the five-minute marks of the clock")
    if blind > asked / 2 or sum(r["pings_good"] for r in new) * 2 < sum(r["pings"] for r in new):
        wrong.append("the ultrasonic sensor hears nothing most of the time "
                     f"({reading['health']['distance']}): see Troubleshooting in docs/leaf_node.md")
    if any(row["rain_switch"] != "ok" for row in new):
        wrong.append("the rain switch is stuck closed: its two wires touch each other")
    told = sum(row["tips"] for row in rows if row["boot"] == info["boot"])
    if len(rows) < 250 and not tips_before <= told <= info["tips_total"]:
        wrong.append(f"{info['tips_total']} tips were counted but {told} are in the diary")
    counted = info["tips_total"] - first["tips_total"]
    if tips and counted != tips:
        wrong.append(f"you were asked for {tips} tips and the leaf counted {counted}: if you made "
                     f"{tips}, look at the gauge's wires, or tip more slowly, and check again")
    elif tips:
        say(f"  {counted} tips by hand, {counted} counted by the leaf")
    if info["write_errors"]:
        wrong.append(f"{info['write_errors']} lines could not be written ({info['problem']})")
    last = new[-1] if new else {}
    say(f"  {written} new lines; distance {last.get('distance_cm') or '-'} cm, depth "
        f"{last.get('depth_cm') or '-'} cm, {told} tips since power-on, slowest line "
        f"{info['slowest_write_ms']} ms, Wi-Fi {reading['health']['wifi_rssi']} dBm")
    if not tips:
        say("  the firmware's own count of real tips was not checked (--tips 20 does that)")
    return wrong


def second_look(cable, address: str, say=print, clock=time.monotonic,
                sleep=time.sleep) -> list[str]:
    """Stop the running program with Ctrl-C and see that the watchdog does not restart the Pico;
    then start it again. Returns what is wrong."""
    try:
        before = read(address)["boot_id"]
    except (LeafAway, NotADiary, ValueError) as error:
        return [f"the leaf stopped answering before the second look ({error})"]
    good, said = cable("exec", STAY_TEST)
    stayed = good and "STAYED" in said
    cable("reset")
    begin = clock()
    while clock() - begin < 180:
        sleep(5)
        try:
            if read(address)["boot_id"] != before:
                break
        except (LeafAway, NotADiary, ValueError):
            pass
    else:
        return ["the leaf did not come back within three minutes of its restart: pull its plug and "
                "put it back"]
    if not stayed:
        return ["Ctrl-C does not switch the watchdog off on this board, so it restarts while files "
                f"are copied; the leaf itself works. mpremote said: {said[-200:]}"]
    say("  stopped by Ctrl-C the Pico stays up, so files can be copied; the leaf runs again")
    return []


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Update the leaf node, then check it for ten "
                                                 "minutes. config.py is never touched.")
    parser.add_argument("--address", help="the leaf's address (default: the one that "
                                          "scripts/leaf_collect.py knows, or climate-leaf.local)")
    parser.add_argument("--port", help="the Pico's serial port, such as COM3 (default: found by "
                                       "mpremote)")
    parser.add_argument("--check-only", action="store_true", help="copy nothing")
    parser.add_argument("--tips", type=int, default=0, metavar="N",
                        help="you will tip the bucket by hand N times when asked: they must be "
                             "counted, all of them and no more")
    args = parser.parse_args(argv)
    address = (args.address or leaf_collect.load_settings(leaf_collect.FOLDER).get("address")
               or "climate-leaf.local")
    if not leaf_collect.ADDRESS.fullmatch(address):
        parser.error("the address must be like 192.168.1.50 or climate-leaf.local")
    cable = None if args.check_only else Cable(args.port)
    if cable:
        print("Updating the leaf over the cable:")
        problem = install(cable)
        if problem:
            print(f"NOT UPDATED: {problem}.")
            return 1
    print(f"Checking the leaf at {address}:")
    wrong = check(address, args.tips)
    if cable and not wrong:
        wrong = second_look(cable, address)
    for problem in wrong:
        print(f"WRONG: {problem}.")
    if not wrong:
        print("PASS")
    return 1 if wrong else 0


if __name__ == "__main__":
    raise SystemExit(main())
