"""Draw the leaf node's wiring diagram: docs/leaf_node_wiring.svg.

    python scripts/leaf_wiring_diagram.py           # rewrite the SVG
    python scripts/leaf_wiring_diagram.py --check   # exit 1 if it is out of date

The Trig, Echo and rain pins come from firmware/leaf_node/config.example.py,
so the picture always matches the firmware's defaults. Plain SVG, no
dependencies, the same bytes on every run.
"""

from __future__ import annotations

import argparse
import ast
import sys
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "firmware" / "leaf_node" / "config.example.py"
OUT = ROOT / "docs" / "leaf_node_wiring.svg"

# Raspberry Pi Pico W and Pico 2 W header, physical pin -> name. Pin 1 is top
# left with the USB socket at the top; 1-20 run down the left side, 21-40 run
# back up the right side.
PICO_PINS = {
    1: "GP0", 2: "GP1", 3: "GND", 4: "GP2", 5: "GP3", 6: "GP4", 7: "GP5", 8: "GND",
    9: "GP6", 10: "GP7", 11: "GP8", 12: "GP9", 13: "GND", 14: "GP10", 15: "GP11",
    16: "GP12", 17: "GP13", 18: "GND", 19: "GP14", 20: "GP15", 21: "GP16", 22: "GP17",
    23: "GND", 24: "GP18", 25: "GP19", 26: "GP20", 27: "GP21", 28: "GND", 29: "GP22",
    30: "RUN", 31: "GP26", 32: "GP27", 33: "GND", 34: "GP28", 35: "ADC_VREF",
    36: "3V3(OUT)", 37: "3V3_EN", 38: "GND", 39: "VSYS", 40: "VBUS",
}
SENSOR_POWER_PIN = 36           # 3V3(OUT): the sensor runs at 3.3 V, so Echo is 3.3 V
SENSOR_GROUND_PIN = 28
RAIN_GROUND_PIN = 23

RED, ORANGE, GREEN, BLACK, BLUE = "#c62828", "#e65100", "#2e7d32", "#212121", "#1565c0"
INK, MUTED, BOARD = "#1b2733", "#5b6773", "#1f6f50"
FONT = "DejaVu Sans, Arial, Helvetica, sans-serif"

TOP, STEP = 150, 22             # y of pin 1 and pin 40; spacing between pins
LEFT_X, RIGHT_X = 170, 330      # x of the two pin columns


def gp_pins() -> dict[str, int]:
    """TRIG_PIN, ECHO_PIN and RAIN_PIN (GP numbers) from the example config."""
    tree = ast.parse(CONFIG.read_text(encoding="utf-8"))
    values = {target.id: node.value.value for node in tree.body
              if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
              for target in node.targets}
    return {key: values[key] for key in ("TRIG_PIN", "ECHO_PIN", "RAIN_PIN")}


def physical(gp: int) -> int:
    return next(pin for pin, name in PICO_PINS.items() if name == f"GP{gp}")


def wires() -> list[tuple[int, str, str, str]]:
    """(physical pin, colour, what it joins, the sensor end) for every wire."""
    gp = gp_pins()
    return [
        (SENSOR_POWER_PIN, RED, "sensor", "VCC"),
        (physical(gp["TRIG_PIN"]), ORANGE, "sensor", "Trig"),
        (physical(gp["ECHO_PIN"]), GREEN, "sensor", "Echo"),
        (SENSOR_GROUND_PIN, BLACK, "sensor", "GND"),
        (physical(gp["RAIN_PIN"]), BLUE, "rain", "wire A"),
        (RAIN_GROUND_PIN, BLACK, "rain", "wire B"),
    ]


def pin_xy(pin: int) -> tuple[int, int]:
    if pin <= 20:
        return LEFT_X, TOP + (pin - 1) * STEP
    return RIGHT_X, TOP + (40 - pin) * STEP


def text(x, y, content, size=12, colour=INK, anchor="start", weight="normal") -> str:
    return (f'<text x="{x}" y="{y}" font-family="{FONT}" font-size="{size}" fill="{colour}" '
            f'text-anchor="{anchor}" font-weight="{weight}">{escape(content)}</text>')


def svg() -> str:
    used = {pin: (colour, end) for pin, colour, _, end in wires()}
    out = ['<svg xmlns="http://www.w3.org/2000/svg" width="980" height="700" '
           'viewBox="0 0 980 700" role="img" aria-label="Wiring of the Climate Mesh leaf '
           'node: Raspberry Pi Pico W or Pico 2 W, ultrasonic sensor and rain gauge">',
           '<rect width="980" height="700" fill="#ffffff"/>',
           text(32, 42, "Climate Mesh leaf node: wiring", 22, weight="bold"),
           text(32, 66, "Raspberry Pi Pico W or Pico 2 W (same pins). No breadboard, no "
                "soldering: one jumper wire per pin.", 13, MUTED)]

    # The board, its USB socket and its 40 pins.
    out.append(f'<rect x="{LEFT_X - 30}" y="{TOP - 42}" width="{RIGHT_X - LEFT_X + 60}" '
               f'height="{19 * STEP + 84}" rx="10" fill="{BOARD}"/>')
    out.append(f'<rect x="{(LEFT_X + RIGHT_X) // 2 - 22}" y="{TOP - 56}" width="44" '
               'height="26" rx="4" fill="#b0bec5" stroke="#78909c"/>')
    out.append(text((LEFT_X + RIGHT_X) // 2, TOP - 62, "USB", 11, MUTED, "middle"))
    out.append(text((LEFT_X + RIGHT_X) // 2, TOP - 14, "Pico W or Pico 2 W", 13,
                    "#ffffff", "middle", "bold"))
    for pin, name in PICO_PINS.items():
        x, y = pin_xy(pin)
        left = pin <= 20
        inside = x + 12 if left else x - 12
        if pin in used:
            colour = used[pin][0]
            out.append(f'<circle cx="{x}" cy="{y}" r="7" fill="#fff8e1" stroke="{colour}" '
                       'stroke-width="3"/>')
            out.append(text(inside, y + 4, name, 10, "#ffffff", "end", "bold"))
            out.append(text(x + 38, y - 6, f"pin {pin} {name}", 11, colour, weight="bold"))
        else:
            out.append(f'<circle cx="{x}" cy="{y}" r="5" fill="#d4af37" stroke="#8d6e1f"/>')
            out.append(text(inside, y + 4, name, 9, "#bfe3d0", "start" if left else "end"))
            out.append(text(x - 38 if left else x + 38, y + 4, str(pin), 10, MUTED,
                            "end" if left else "start"))

    # The two parts, with their terminals in their real order.
    out.append('<rect x="640" y="120" width="320" height="210" rx="10" fill="#eef3f9" '
               'stroke="#90a4ae"/>')
    out.append(text(662, 148, "Ultrasonic distance sensor", 15, weight="bold"))
    out.append(text(662, 168, "HC-SR04P or RCWL-1601, powered at 3.3 V", 12, MUTED))
    for cx in (820, 900):
        out.append(f'<circle cx="{cx}" cy="250" r="30" fill="#cfd8dc" stroke="#78909c" '
                   'stroke-width="2"/>')
        out.append(f'<circle cx="{cx}" cy="250" r="16" fill="#90a4ae"/>')
    out.append(text(860, 304, "faces down at the water", 11, MUTED, "middle"))
    out.append('<rect x="640" y="430" width="320" height="170" rx="10" fill="#eef3f9" '
               'stroke="#90a4ae"/>')
    out.append(text(662, 458, "Rain gauge (tipping bucket)", 15, weight="bold"))
    for i, line in enumerate(("Misol spare part: a reed switch closes",
                              "once each time the bucket tips. Use the",
                              "two middle wires of the cut RJ11 cable,",
                              "either way round.")):
        out.append(text(662, 482 + i * 17, line, 12, MUTED))

    terminals = {"VCC": 196, "Trig": 226, "Echo": 256, "GND": 286,
                 "wire A": 552, "wire B": 576}
    # Each wire turns at its own x. Wires climbing to the sensor turn further
    # right the lower their pin; wires dropping to the rain gauge the other way
    # round. That way no two wires cross.
    climbing = sorted((p for p in used if terminals[used[p][1]] < pin_xy(p)[1]),
                      key=lambda p: pin_xy(p)[1])
    dropping = sorted((p for p in used if terminals[used[p][1]] >= pin_xy(p)[1]),
                      key=lambda p: pin_xy(p)[1], reverse=True)
    for lane, pin in enumerate(climbing + dropping):
        colour, end = used[pin]
        x, y = pin_xy(pin)
        turn, end_y = 484 + lane * 22, terminals[end]
        out.append(f'<polyline points="{x + 7},{y} {turn},{y} {turn},{end_y} 634,{end_y}" '
                   f'fill="none" stroke="{colour}" stroke-width="3.5" stroke-linejoin="round"/>')
        out.append(f'<circle cx="634" cy="{end_y}" r="5" fill="{colour}"/>')
        out.append(text(648, end_y + 4, end, 12, colour, weight="bold"))

    notes = [
        "Pin numbers count round the board: 1 at the top left (USB at the top), down to 20,",
        "then 21 at the bottom right back up to 40. config.py uses the GP numbers.",
        "VCC goes to pin 36, 3V3(OUT). Never use pin 39 or 40 (5 V): the sensor's Echo",
        "would then be 5 V, too much for the Pico.",
    ]
    for i, line in enumerate(notes):
        out.append(text(32, 640 + i * 16, line, 12, INK if i >= 2 else MUTED,
                        weight="bold" if i == 2 else "normal"))
    out.append("</svg>")
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="exit 1 if the SVG is out of date")
    args = parser.parse_args(argv)
    drawing = svg()
    if args.check:
        current = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
        if current != drawing:
            print(f"{OUT.relative_to(ROOT)} is out of date: run python scripts/leaf_wiring_diagram.py")
            return 1
        print(f"{OUT.relative_to(ROOT)} is up to date.")
        return 0
    OUT.write_bytes(drawing.encode("utf-8"))
    print(f"Wrote {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
