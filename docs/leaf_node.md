# Leaf node: a Pico 2 W that watches one spot for flooding

A **leaf node** is a small sensor box that measures two things at one place: how
deep any standing water is, and how much rain has fallen. It is a Raspberry Pi
Pico W (or Pico 2 W) with an ultrasonic distance sensor pointing down at the
ground and a tipping-bucket rain gauge. It sends its reading over Wi-Fi to the
Climate Mesh hub (the Raspberry Pi 5), where it takes the place of one of the 20
mesh nodes.

**Why.** Official rain and river gauges can be kilometres from the street that
actually floods. A leaf watches the exact spot that matters, for the price of
hobby parts. The hub treats it like every other data source: the same reading
shape, the same risk engine, and the label **Physical Sensor** only while the
leaf is really answering.

**Status, honestly.** Everything here was written and tested in software before
the parts arrived: the firmware's logic, the hub's polling and checks, the
dashboard panel and the demo story are covered by automated tests that use
stand-ins for the Pico and its sensors (`tests/test_leaf_*.py`). On 28 December
2026 one node was put together and the firmware ran on the real parts for the
first time, without a change. In a small box, empty and then with 0.9 and 1.9 cm of
still water on a ruler, the node's means of 8 readings were 0.00, 0.76 and 1.80 cm;
single readings were off by up to 0.7 cm. One series was disturbed while the water
settled (1.1 to 7.4 cm at a depth of 1.9 cm) and was measured again; both are kept.
This is a first indoor bench check, not an accuracy for a flood: no deeper water,
no moving water, no rain and nothing outdoors has been measured, the rain per tip
is still the maker's figure, and the node is held by tape and staples, not yet in
its box. All numbers: [the first readings](../evidence/leaf-depth/2026-12-28/README.md).

## How it works

1. Every 2 seconds the Pico sends five ultrasonic pings and keeps the middle
   distance (the **median**, so one stray echo cannot move it). If most pings
   fail, it reports no distance rather than a guess.
2. **Depth** = the dry baseline distance (measured once, when the spot is dry)
   minus the distance now.
3. Each time the rain gauge's bucket tips, a magnet closes a switch for a moment:
   one tip is 0.2794 mm of rain unless you calibrate it. A second closure within
   half a second of a counted tip is ignored, because switches "bounce" (this is
   called **debouncing**). It keeps the rain for the last 60 minutes and for today.
4. The Pico answers `http://<its address>/reading` with its latest reading as
   **JSON** (plain text in a standard format a program can read).
5. The hub asks for it every 2 seconds. The Pi only makes outgoing requests: it
   opens no port, and the dashboards stay on `127.0.0.1`. The hub checks every
   field, the size and the timing of the answer before using it.
6. The node's **water level** is the larger of two figures: today's rain, put
   through the same formula the recorded-event replay uses for Environment
   Agency rain gauges; and the depth, on this site's own scale. On that scale
   "dry" is the node's normal level and the depth at which the site floods is
   **4.5 m**, the level at which the engine's water score turns CRITICAL. So the
   metres on the dashboard are the engine's scale, not the depth of the water.
7. The leaf measures nothing else. The node's temperature, humidity, wind and so
   on come from the live weather API (or the simulation when offline), so the
   reading is flagged `estimated`, as the Vernier node's is.
8. **Honesty rules.** The node is labelled Physical Sensor only while a fresh,
   valid answer is behind it. If the leaf stops answering, its last reading is
   kept for up to 60 seconds flagged `stale`, then the node goes back to its
   normal source flagged `missing`. A leaf that has never answered is never
   called Physical Sensor.
9. **Never calm without data.** "No depth" is never read as "dry". If water was
   up when the leaf stopped answering or its sensor stopped seeing, the last
   level is kept, flagged `stale`, until there is a depth again. If the water was
   rising and is now too close to measure, the node shows the highest level. One
   reading alone changes nothing, except the first one after the hub starts: the
   middle one of the last three depths counts, so an insect that crosses the beam
   and then sits on the sensor raises no level, and a stray "dry" echo under water
   ends none. A flood is seen one reading (2 seconds) later for it. A sensor that
   hears the water only now and then is believed when two depths within a minute
   agree to 3 cm and nothing sat on the sensor in between. Something in the beam for
   two readings or more still counts as water. A distance that has not moved by a
   millimetre for two days is no depth: outdoors the warmth of the air alone moves the
   echo of a working sensor more than that. In a heated room or a culvert it may not,
   and then a healthy sensor is called stuck until its distance moves. If the hub restarts while a sensor is silent
   or under water, a high level is read back, flagged `stale`, and the alert says
   when it was measured.
   After 60 seconds without a depth an alert says "Check the sensor". The full
   table is at the top of `sensors/leaf_adapter.py`.

## 1. Parts, and what to check

| Part | What to check |
|---|---|
| Raspberry Pi Pico W or Pico 2 W, headers fitted | Which one is it? The board says "Pico W" or "Pico 2 W", and the big square chip says RP2040 (Pico W) or RP2350 (Pico 2 W). Step 3 needs this. A board without the "W" has no Wi-Fi and will not work. |
| Ultrasonic sensor: HC-SR04P or RCWL-1601 | Four pins marked VCC, Trig, Echo, GND. It must be a 3.3 V type, like these two. The plain HC-SR04 (no "P") needs 5 V and must not be wired this way. |
| Misol tipping-bucket rain gauge | The bucket inside rocks freely from side to side and clicks. The cable ends in a phone-style RJ11 plug. |
| Jumper wires | Female-to-female for the sensor (four), male-to-female for the rain gauge (two). |
| Micro-USB cable | It must carry data, not just power: with a charge-only cable the computer never sees the Pico. |
| Phone charger | Any 5 V USB phone charger. |
| Plastic food box | The case. It keeps the Pico dry. |

## 2. Wiring

Unplug the USB cable before connecting or moving any wire. One jumper wire goes
on each pin: no breadboard and no soldering are needed.

| From | Pico pin | Pico name | Suggested wire |
|---|---|---|---|
| Sensor VCC | pin 36 | 3V3(OUT) | red |
| Sensor Trig | pin 32 | GP27 | orange |
| Sensor Echo | pin 31 | GP26 | green |
| Sensor GND | pin 28 | GND | black |
| Rain gauge wire A | pin 27 | GP21 | blue |
| Rain gauge wire B | pin 23 | GND | black |

![Wiring of the leaf node: Pico W or Pico 2 W, ultrasonic sensor and rain gauge](leaf_node_wiring.svg)

- **Counting pins.** Hold the Pico with the USB socket at the top. Pin 1 is top
  left; the numbers run down the left side to 20, then from 21 at the bottom
  right back up to 40 at the top right. `config.py` uses the GP numbers; you
  count the pin numbers.
- **VCC goes to pin 36, 3V3(OUT), never to pin 39 or 40.** Those two carry 5 V,
  and at 5 V the sensor's Echo signal would be too high for the Pico's pins.
  Powered from 3.3 V, the Echo signal is 3.3 V and safe without any extra parts.
- **Rain gauge.** Cut the RJ11 plug off and strip about 1 cm of insulation from
  the **two middle wires** (the reed switch is on those two; the outer ones are
  unused). Twist each bare wire tightly round the metal pin of a male jumper end
  and wrap it in insulating tape. Either way round is fine. You will check it in
  step 5: tipping the bucket by hand makes `tips_total` go up.

The diagram is drawn from the firmware's own settings by
`python scripts/leaf_wiring_diagram.py`, so it always matches them.

## 3. Put MicroPython on the Pico

**MicroPython** is a small version of Python that runs on the Pico. It comes as
a **UF2** file, the firmware format the Pico accepts when it pretends to be a USB
drive.

1. Download the **latest release** UF2 for your board from the official
   MicroPython pages:
   - **Pico W:** <https://micropython.org/download/RPI_PICO_W/> (a file named
     like `RPI_PICO_W-20260824-v1.29.0.uf2`)
   - **Pico 2 W:** <https://micropython.org/download/RPI_PICO2_W/>. Take the
     ordinary file (`RPI_PICO2_W-20260824-v1.29.0.uf2` or newer), not the one
     with RISC-V in its name.

   Raspberry Pi's own guide to this step is at
   <https://www.raspberrypi.com/documentation/microcontrollers/micropython.html>.
2. Hold down the white **BOOTSEL** button, plug the USB cable into the computer,
   then let go. A drive appears, called **RPI-RP2** (Pico W) or **RP2350**
   (Pico 2 W).
3. Drag the UF2 file onto that drive. The Pico restarts and the drive
   disappears: MicroPython is installed. If the drive stays, the file is probably
   for the other board; download the right one.

## 4. Copy the leaf node's files

**mpremote** is the MicroPython project's command-line tool for talking to the
Pico. These steps work on a laptop or on the Pi.

1. Install it: `pip install mpremote` (inside the project's `.venv` is fine).
2. Go to the firmware folder and make your own settings file:
   ```bash
   cd firmware/leaf_node
   cp config.example.py config.py        # Windows: copy config.example.py config.py
   ```
3. Open `config.py` and put your Wi-Fi name and password between the quotes. It
   must be a 2.4 GHz network with an ordinary password, such as a home router or
   a phone hotspot. Networks that also ask for a username, such as eduroam, do
   not work. Leave the other settings for now. `config.py` is git-ignored:
   never commit it, because it holds your password.
4. Plug the Pico in normally (no BOOTSEL) and copy the five files to it. The
   colon means "onto the Pico":
   ```bash
   mpremote cp leaf_logic.py leaf_diary.py leaf_hw.py main.py config.py :
   mpremote reset
   ```
   For a leaf that already works, step 9 has one command that brings it up to date
   and leaves its `config.py` alone.

## 5. First power-on: find the leaf's address

1. With the Pico still plugged into the computer, run `mpremote` on its own.
   That opens the Pico's console, its Python prompt (the **REPL**). Press
   **Ctrl-C** to stop the leaf, then **Ctrl-D** to restart it and watch it
   start:
   ```text
   Climate Mesh leaf node on Raspberry Pi Pico 2 W with RP2350
   Joining Wi-Fi 'your-network', attempt 1
   Ready: http://192.168.1.50/reading
   ```
   Press **Ctrl-]** to leave mpremote; the leaf keeps running.
2. The number after `http://` is the leaf's **IP address**, its address on the
   network. Write it down. On a computer on the same Wi-Fi, open
   `http://<that address>/reading` in a web browser to see the reading. Many
   networks also reach it as `http://climate-leaf.local/reading`.
3. Check the rain gauge: tip the bucket by hand a few times, wait two seconds
   and refresh the page. `tips_total` should go up by one per tip.
4. Ask whoever runs the router to give the Pico a fixed (reserved) address, or
   the address may change when it restarts.
5. Move the Pico to the phone charger. It starts by itself at power-on. Its LED
   blinks slowly while it joins Wi-Fi, then goes off, and flashes briefly each
   time the hub asks for a reading.

What the reading's fields mean:

| Field | Meaning |
|---|---|
| `distance_cm`, `depth_cm` | Sensor to surface, and water depth (empty when the sensor gave no good distance) |
| `dry_distance_cm` | The dry baseline in `config.py` |
| `tips_total`, `rain_60min_mm`, `rain_today_mm`, `rain_day` | Bucket tips since power-on, rain in the last hour and today. `rain_day` is the London date, or `boot+0` until the clock is set |
| `seq`, `boot_id`, `uptime_s`, `age_s` | Measurement number, a random name for this power-on, seconds since power-on, and how old this measurement is |
| `health` | `distance` (`ok`, or why not), pings that worked, the rain switch, the clock, Wi-Fi signal strength in dBm (closer to 0 is stronger) |

## 6. Connect it to the hub

1. On the Pi, open `data/sensor_config.json` and fill in its `leaf_node` section:
   - `address`: the leaf's IP address, such as `"192.168.1.50"`;
   - `node_id`: the mesh node the leaf stands in for (default `REGENTS-CANAL`);
   - `flood_depth_cm`: the depth of water at which this spot counts as flooded;
   - `dry_depth_cm`: a depth that still counts as dry (0.5 cm absorbs ripples).
2. Check the connection:
   ```bash
   python scripts/leaf_check.py
   ```
   It asks the leaf once, through the same code the engine uses, and ends with
   `RESULT: LEAF NODE LIVE` or `RESULT: NO VALID ANSWER` and the reason.
3. Run the engine with the leaf:
   - `python run.py --mode leaf`: the leaf plus live weather for every other node
     (offline, the others fall back to the labelled simulation);
   - `python run.py --mode auto`: the usual automatic choice, plus the leaf;
   - `python run.py --mode leaf-bench --judge-mode`: the leaf over the digital
     twin, for a live demo ([the demo script](leaf_node_demo.md)).
4. Open the dashboard (`python -m streamlit run dashboard/app.py`). The
   **Hardware Readiness** tab shows the leaf's address, how old its last reading
   is, the depth, the rain tips, the water level used and its health. The node
   carries the Physical Sensor badge while the leaf answers.

## 7. Calibrate

### The dry baseline (for depth)

1. Fix the sensor in its final place, pointing straight down at the dry ground
   (or at the normal water surface, if it watches a pond or a channel), with
   nothing else in the beam. Mount it so the highest water you expect stays at
   least 10 cm below the sensor: the first 2 to 3 cm in front of it are a
   **blind zone** it cannot measure.
2. Open `http://<address>/reading`, note `distance_cm` three times a few seconds
   apart, and take the middle value.
3. Put that number in `config.py` as `DRY_DISTANCE_CM`, then copy the settings
   again: `mpremote cp config.py :` and `mpremote reset`.
4. Check that `depth_cm` now reads 0.0, or within a few millimetres of it.

Also set `AIR_TEMP_C` to the usual air temperature there. Sound travels a little
faster in warm air: at 50 cm a 10 °C change shifts the distance by about 0.9 cm.

### The rain gauge (funnel-area method)

1. Measure the funnel's opening with a ruler, in centimetres, and work out its
   area in cm²: length × width for a rectangle, 3.14 × (diameter ÷ 2)² for a
   circle.
2. Note `tips_total` from `http://<address>/reading`.
3. With a kitchen measuring jug, pour a known volume **V** of water, such as
   100 ml, **slowly** into the funnel: over a minute or more, like rain.
4. When the dripping stops, note `tips_total` again. The difference is **N**,
   the number of tips.
5. Work out the rain per tip. V ml spread over the funnel's area is V ÷ area cm
   of rain, which is 10 × V ÷ area mm. Shared over N tips:

   **mm_per_tip = 10 × V ÷ (area × N)**

   For example, area 55 cm², 100 ml and 65 tips give 10 × 100 ÷ (55 × 65) =
   0.28 mm per tip.
6. Repeat two or three times and take the average. Put it in `config.py` as
   `MM_PER_TIP`, copy `config.py` again and reset.

## 8. Check the depth sensor against a ruler

Before quoting how accurate the leaf is, measure it. This is a **static bench
test**, modelled on the one a University of Leeds team used on commercial flood
sensors: Bond, S., Ogundipe, F., Naz, F., Brown, H. and Keevil, G. (2026),
*Creating a digital smart flood warning system for surface water flooding in West
Yorkshire: Laboratory Report*, V1.0, 20 May 2026, iCASP, University of Leeds
([PDF](https://icasp.org.uk/wp-content/uploads/sites/13/2026/07/Laboratory-report-sensor-validation-Creating-a-digital-smart-flood-warning-system-for-surface-water-flooding-in-West-Yorkshire.pdf)).
They held water at known depths, took several readings at each, and reported the
error (mean sensor depth minus the reference depth) and its spread. The three
LoRaWAN ultrasonic sensors they tested cost £315 to £607 each (their August 2025
prices). For comparison, each sensor in New York's FloodNet street-flooding
network costs about $200 (Derouin, S. (2024), "Alerting communities to
hyperlocalized urban flooding", *Eos*, 9 May 2024,
<https://eos.org/research-spotlights/alerting-communities-to-hyperlocalized-urban-flooding>).
This leaf is made from hobby parts. It has had this check once, in an empty box and at
two depths of water, 0.9 and 1.9 cm
([the first readings](../evidence/leaf-depth/2026-12-28/README.md)). That is too little
to state an accuracy for flood water, so none is stated here.

You need: a straight-sided tub at least 30 cm across (a plastic storage box),
a ruler, a jug of water, and something to hold the sensor steady.

1. Fix the sensor above the middle of the empty tub, pointing straight down,
   30 to 40 cm above the bottom. A wide tub matters: in the Leeds tests the
   sensors were more precise in a wide tank than in a narrow channel, which the
   authors put down to edge effects from the channel's walls and the width of
   the sound beam.
2. Stand the ruler upright against the inside wall, zero at the bottom.
3. Set the dry baseline for this set-up (step 7) so the empty tub reads about
   0 cm.
4. Run the check from the laptop or the Pi:
   ```bash
   python scripts/leaf_depth_check.py                # levels 0, 2, 4, 6, 8, 10 cm, 5 readings each
   python scripts/leaf_depth_check.py --levels 0,3,6,9 --readings 8
   ```
5. At each level, pour water up to the mark, wait until the surface is
   completely still, and read the ruler at eye level. If it is not exactly the
   planned depth, type what it shows; then press Enter. Do not touch the tub
   while it records (about 10 to 15 seconds).
6. The results go to `evidence/leaf-depth/<date-time>/`:
   - `depth_check.md`: for each level, the number of readings, the mean sensor
     depth, the **mean error** (positive means the sensor reads too deep), the
     **SD** (standard deviation: how much repeated readings scatter) and the
     **error range**, plus a row for all levels together;
   - `depth_check.json`: the same with every reading;
   - `depth_check.png`: sensor depth against ruler depth, with the 1:1 line
     where the two would agree exactly.

This checks still water only. Moving water, rain on the surface and floating
debris are not tested (the Leeds report found that readings scatter more when the
water moves). Like that report, it is a bench check, not a certified
calibration.

## 9. Leave it outside for weeks

The leaf can stand outside alone, for up to three months. It needs only its phone
charger: no hub, no computer, and no Wi-Fi either once its clock has been set. It
remembers by itself, in a **diary** on its own flash memory, and you fetch the
lines when you are at home.

**What is in the diary.** One line every five minutes: the time (UTC), the tips
since the last line, the middle distance and depth of those five minutes, how many
pings were good, how long the Pico has been on, and whether the rain switch was
stuck.

**What it does when things go wrong**

| What happens | What you lose |
|---|---|
| The power fails, even in the middle of writing | At most the five minutes since the last line. The lines before are safe. |
| The power comes back but the Wi-Fi does not | Nothing. The leaf counts and writes without Wi-Fi. Its lines have no time yet; they get it as soon as the clock is set again, or when you collect them. Only if the power fails a second time before that, nobody can tell their time, and they are marked so. |
| Nobody collects for a very long time | A Pico 2 W keeps the last 114 days, a Pico W about a third of that. Then the oldest 3.6 days go first. |
| The program hangs | The chip's own watchdog restarts it. |

**Before you hang it up**

1. With the Pico on the USB cable, bring its program up to date and let it be
   watched for ten minutes. This copies only what changed and never copies, opens
   or prints `config.py`, so your password and settings stay as they are:
   ```bash
   python -m pip install mpremote
   python scripts/leaf_update.py --address 192.168.1.50 --tips 20
   ```
   When it asks, tip the bucket by hand exactly 20 times: the leaf must count 20,
   not 19 and not 21. Without `--tips 20` everything else is checked, and it says
   that the count is not. At the end it stops the program once and starts it again,
   to see that a later copy will not be cut off. The last line says `PASS`, or what
   is wrong. Without the cable, `--check-only` does the ten minutes again.
2. Pull the plug once, put it back, and collect (below). It must show one short gap.

**Where to hang it**

- **The rain gauge** needs open sky: not under a tree, a roof edge or a washing
  line, and away from walls and fences by at least twice their height if the place
  allows it. It must stand **level**, or the bucket tips too early or too late, and
  firm, so that wind does not shake it. Look for leaves in the funnel every week or
  two. In frost and snow it measures nothing useful.
- **The depth sensor** looks straight down at hard ground, with nothing in its beam.
- **The Pico** stays in its closed box, with the cables coming in from below.
- **The charger stays dry**: indoors, with only the thin USB cable going outside.
  Never put the charger or an extension lead in the rain.
- The leaf must be in reach of your Wi-Fi. `wifi_rssi` in `http://<address>/reading`
  should be better (closer to 0) than about -75.

**Set the zero** when it hangs in its final place and the ground is dry: do "The dry
baseline" in step 7 again, and set `AIR_TEMP_C` to the usual temperature of the
season. The rain does not depend on it.

**Collect** whenever your computer is at home. This fetches what is new, never twice:

```bash
python scripts/leaf_collect.py --address 192.168.1.50    # later without the address
```

It says in one line what came and where the gaps are, and adds the lines to
`leaf_diary/diary.csv`. That folder is git-ignored and private. Close the file in
your spreadsheet program first.

**Compare its rain with an official gauge.** The Environment Agency publishes what its
rain gauges measure every 15 minutes. Say once where the leaf stands:

```bash
python scripts/leaf_compare.py --lat <latitude> --lon <longitude>    # later without both
```

It takes the nearest official gauge and compares only the hours that both measured from
end to end: the totals, the hours in which only one saw rain, and how much of the
official rain the leaf caught. That is a check of the 0.2794 mm per tip, which is the
maker's number. It gives a verdict only after 25 mm of rain on 8 rainy days (days with at
least 1 mm) at the official gauge; before that it says that there is too little rain.
Both numbers were fixed before the leaf had stood outside for a day. A difference can
also come from the place, a wall close by for example, so do the jug test in step 7
before you change `MM_PER_TIP`.

**Two reports, one of them private.** `leaf_diary/compare/` has the dates, the amounts and
the gauge's name. Do not publish it: the official numbers are public, so anybody could
find the gauge from them, and with it your part of town. `evidence/leaf-rain/` gets a
second report with neither place nor dates, for publication.

## Troubleshooting

| Problem | What to try |
|---|---|
| The BOOTSEL drive does not appear | Hold the button down *before* plugging in. Try another cable: some only charge. |
| The drive appears but the file does not take | It is the other board's file (RP2040 and RP2350 need different ones). |
| `This MicroPython has no Wi-Fi` | You flashed the Pico (non-W) firmware. Flash the Pico W or Pico 2 W file. |
| `config.py is missing` | Do step 4.2 and copy `config.py` to the Pico. |
| `wrong password` or `network not found` | Check the name and password in `config.py`. The Pico only sees 2.4 GHz Wi-Fi. |
| `leaf_check.py` says `could not reach the leaf` | Are the leaf and the Pi on the same Wi-Fi? Guest and school networks often stop devices talking to each other; a phone hotspot or home router is fine. Has the address changed? Does `http://<address>/reading` open in a browser? |
| `health.distance` is `no_signal` | The sensor is not answering: check all four wires, and that VCC is on pin 36 and GND on pin 28. Trig and Echo may be swapped. |
| `no_echo` or `too_far` | Nothing within range, or a soft (cloth, foam, snow) or tilted surface that sends the sound away. |
| `too_close` | Something is within 3 cm of the sensor, or there is water or condensation on its face. After rising water it is read as the water itself. |
| `leaf_check.py` or the dashboard says `moved` or "knocked" | The surface is further away than the dry ground (by over a tenth, and over 3 cm). Straighten the sensor, then redo the dry baseline. |
| Depth is not 0 when dry | Redo the dry baseline. Check nothing else is in the beam and `AIR_TEMP_C` is about right. |
| Tips do not count | Use the two middle wires of the cable, and check the twists are tight. |
| `rain_switch` is `stuck_closed` | The two rain-gauge wires are touching each other. |
| It restarts every 10 seconds with `Leaf node stopped` | Read the message: it says what went wrong. Press Ctrl-C in mpremote to stop it while you fix it. |
| `leaf_collect.py` says `keeps no diary yet` | The leaf runs an older program: `python scripts/leaf_update.py` (step 9). |
| `leaf_collect.py` says `The leaf's clock is not set` | The Wi-Fi has no internet, or it blocks the time service (NTP). The lines get their time from your computer's clock. |
| mpremote cannot find the Pico | Use a data cable; close any other program using the Pico (such as Thonny). On Linux, add yourself to the `dialout` group. |
| The dashboard says no leaf has been polled | The engine is not running in `leaf`, `leaf-bench` or `auto` mode, or `leaf_node.address` is empty. |

## Safety

- **Low voltage only.** The leaf runs from a 5 V USB phone charger. Never
  connect anything to the mains.
- **Keep the Pico and the charger dry.** Keep the Pico in the closed food box
  with the cable coming in from below, and the charger indoors or somewhere
  sheltered. Unplug before touching anything wet. The sensor looks out through
  two holes in the bottom of the box: keep its face dry.
- **Never put anything in a real drain, river or watercourse, or on a road or
  pavement** where it could trip someone, be hit, or be swept away. Do not lean
  over water to fit or check it.
- **Get permission before mounting it anywhere,** from whoever owns the site,
  and tell the site team what it is.
- **It is not an official warning system.** Its alerts are decision support;
  always follow official flood warnings.

## What has been checked, and what has not

- **Checked in software:** the firmware's logic (ping filtering, depth, debounce,
  the rain windows, London time, the web answer), the firmware's hardware layer
  with stand-ins for the pins, Wi-Fi and clock, the hub's polling and checks
  against a stand-in leaf (fresh, stale, malformed, oversized, timed-out,
  wrong-type and replayed answers), the engine's verdicts in the demo story, the
  dashboard panel and the two scripts.
- **The diary, checked on a simulated Pico:** the firmware under the real MicroPython
  1.29.0 with its real file system, on a stand-in for the flash chip. The power was cut
  at every step of a write in four ways, and 400 times in a row: no finished line was
  lost or torn (`tests/micropython/power_cut.py`). Ninety days with twelve power cuts:
  25,761 lines, none missing, and the busiest block of the flash was erased under 500 times of
  the 100,000 it is made for (`tests/micropython/ninety_days.py`). Not yet on the real
  Pico: a real power cut, the watchdog, weeks of running, and whether tips are counted
  while the flash is written (`scripts/leaf_update.py` tries that one).
- **Checked against the official documentation:** the MicroPython features used
  (`machine.Pin`, `machine.time_pulse_us`, `Pin.irq`, `network.WLAN`, `ntptime`,
  `socket`, `mpremote`), for MicroPython 1.29.
- **Checked once on the real parts, on a bench (28 December 2026):** the firmware
  on a Pico 2 W with MicroPython 1.29.0, joining a Wi-Fi network and answering
  `GET /reading`; the distance to a bare floor (70.9 cm, ruler 71 cm); an empty box and
  two depths of still water, 0.9 and 1.9 cm, the second after a disturbed series.
  [Numbers and limits](../evidence/leaf-depth/2026-12-28/README.md).
- **Checked without the firmware:** the rain gauge's switch. Before the firmware was on
  the board, a small test program with the same rule for bounces counted 37 tips made
  by hand.
- **Not checked yet:** the firmware's own count of real tips (`--tips 20` in step 9 is
  made for that), deeper, moving or dirty
  water, the sensor's full range, the rain per tip with a known volume of water
  (step 7), real rain, Wi-Fi on your network, days of running, the closed box, and
  outdoor use. Run step 8 on your own node and keep its results as evidence.
