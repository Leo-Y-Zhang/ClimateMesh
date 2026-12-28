# The leaf node's first real readings, 28 December 2026

A first bench check of one leaf node, indoors. It is not an accuracy for a flood.

**The node.** A Raspberry Pi Pico 2 W, a 3.3 V ultrasonic distance sensor and a tipping-bucket rain gauge, wired as
in [the guide](../../../docs/leaf_node.md). Tape and staples hold it together; it is not in its box yet. The firmware
in `firmware/leaf_node/` ran on real MicroPython (1.29.0) for the first time, without a change. It joined the Wi-Fi in
9 seconds and answered `GET /reading`.

## Depth against a ruler

A small box, about 4 cm deep and the size of a dictionary, with the sensor 31.4 cm above its bottom: first empty, then
with two depths of water. The ruler was read by eye, to about 1 mm. The node was read over Wi-Fi, 8 measurements each
time, with its air temperature set to 20 °C.

| Ruler (cm) | Mean of the node (cm) | The 8 readings (cm) |
|---:|---:|---|
| 0, the empty box | 0.00 | 0.0 eight times |
| 0.9 | 0.76 | 0.5, 1.6, 1.0, 0.5, 0.5, 1.0, 0.5, 0.5 |
| 1.9 | 1.80 | 1.8 eight times |

With the box empty and then with 0.9 and 1.9 cm of still water the means were 0.00, 0.76 and 1.80 cm. The mean error of
the 16 readings with water is -0.12 cm (-0.08 cm when the 8 of the empty box are counted too, as the report does);
single readings were off by -0.4 to +0.7 cm. The project's own report is [depth_check.md](depth_check.md), with every
reading in [depth_check.json](depth_check.json).

**One series is not in that table.** A first series at 1.9 cm was disturbed while the water settled and read 1.1 to
7.4 cm: 1.1, 7.4, 6.5, 6.5, 6.5, 5.6, 3.0 and 5.6. The same depth was measured again about a minute later, and that
second series is the one in the table. The first is kept in `depth_check.json` under `left_out`. It matters: seven
readings in a row were too deep, so the hub's rule of taking the middle one of three depths would not have removed them.

## Distance to the floor

Bare floor: 70.9 cm by the node (the middle one of ten readings, 70.5 to 70.9 cm; all 50 pings came back), 71 cm by the
ruler. While the sensor was being moved about, its readings jumped or had no echo.

## Rain gauge

The bucket was tipped by hand for about 40 seconds, a few minutes before the firmware was put on the board. A small test
program on the Pico counted with the firmware's rule (after a counted tip, nothing counts for half a second): 37 tips
from 56 closings of the switch, the other 19 ignored as bounces. The firmware's own count of real tips has not been
checked, and no separate count of the tips was recorded. No known volume of water has been poured through the gauge,
so the rain per tip is still the maker's figure, 0.2794 mm.

## What this does not show

- Two depths of water only, 0.9 and 1.9 cm: nothing about 5, 10 or 50 cm of water.
- Still water only: no flow, waves, rain on the surface or dirt.
- One node, indoors, for some minutes.
- The box was small. The guide asks for a tub at least 30 cm across, because walls near the beam can disturb it.
- The dry distance was set on the empty box and the program never gives a depth below 0, so the row of the empty box
  is no test of accuracy.
- These readings were taken without the engine and the dashboard: only the node, the ruler script and the hub's check
  of each answer.

The first two rows come from the printed log of a run that was stopped before it wrote its files, so their
measurement numbers (`seqs`) are missing. The node's address on the network is left out.
