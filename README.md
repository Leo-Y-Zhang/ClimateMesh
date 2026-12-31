# Climate Mesh

**Decentralised climate monitoring & AI-powered early-warning mesh — runs on a Raspberry Pi 5.**

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/live-map-flood-demo-dark.png">
  <img alt="The dashboard's first screen in the flood demo: a map of London with twenty places, a red ring around Regent's Canal, strong lines to the three neighbours that agree with it, and beside the map what to do. The top line says that all 20 readings are simulated." src="docs/screenshots/live-map-flood-demo.png">
</picture>

*The first screen in the flood demo. The ring marks the place the message is about, the strong lines go to the
neighbours that see the same, and the top line says what was measured: here nothing, every value is simulated.*

**The problem.** Flood and heat warnings fail exactly where they matter: the
nearest official flood gauge can be kilometres from the stream that actually
overflows, so by the time a warning reaches a community, the water is already
rising. There is a gap between where climate events happen and where they are
measured.

**The solution.** Climate Mesh is a network of 20 environmental "nodes" across
Greater London. It scores each location's climate risk 0–100 in real
time, uses an explainable AI anomaly model plus *mesh correlation* (nearby
nodes confirming a trend) to escalate genuine events, and raises plain-English
alerts with community action playbooks — all on a single Raspberry Pi, offline,
with no cloud subscription.

**What is genuinely novel here.**

- **A canonical reading contract:** physical sensor, live API, and simulation
  all emit the *same* reading shape, so the system is **sensor-ready without
  being sensor-dependent** — a real node joins the mesh by adding one adapter,
  and nothing downstream changes.
- **Mesh agreement as a two-sided trust signal:** a 1.2× escalation fires
  only when **2+ adjacent nodes** agree for the same hazard, and a node that
  is elevated while *no* neighbour agrees is damped (0.75×) and reported as a
  **sensor-check**, not as the hazard — so a single glitching node cannot cry
  wolf. Both directions are tested (`tests/test_corroboration.py`).
- **Provenance-first honesty:** every reading, dashboard panel, alert, and
  export carries its data source (`hardware / api / demo / simulation / archive`) and a
  quality flag — honesty is a designed-in feature, not a disclaimer.
- **One-command reproducibility:** judges can prove the whole system works
  from a clean clone with a single command.

**Measured results** *(from this repo's deterministic simulation/demo pipeline —
not field measurements; the leaf node's
[first bench readings](#leaf-node-raspberry-pi-pico-2-w) are the only check of a
physical sensor here)*:

- **1294/1294 automated tests pass** on Python 3.11 (Linux, 31 December 2026). The project also provides CI for Python 3.11/3.13 and 64-bit Arm Linux, plus `python scripts/judge_validate.py`.
- The demo tour (`python scripts/demo_tour.py`, a few seconds) discriminates
  correctly across scenarios: **normal stays SAFE** (avg risk 0.0, 0 alerts)
  while **flood escalates the right nodes** (Regent's Canal → CRITICAL
  100.0, 4 alerts), and heatwave/smog/storm each escalate their own hazard
  profile. Output is deterministic — repeated runs print identical numbers.
- Runs fully offline on any computer or a Raspberry Pi 5.

> **Honest by design — sensor-ready, not sensor-dependent.**
> Physical sensor support is hardware-ready but **not required** for the current
> demo. Until sensors are connected, Climate Mesh uses clearly-labelled
> **simulated** and/or **live API** data. Every reading shows its source
> (`simulation` / `demo` / `api` / `hardware` / `archive`) so nothing is ever overstated.

Built by a team of two.

---

## The dashboard

An 8-tab Streamlit dashboard reads the same SQLite database the engine writes:

- **Live Map** — one message (where, how bad, what to do, why) beside a map of
  the 20 nodes, coloured by band and sized by risk score. A ring marks the place
  the message is about and strong links go to the neighbours that agree with it.
  A place without a good reading has a question mark, on grey, never on green; if
  its last level was high it keeps that colour, marked as old. The map is drawn in
  the page itself, on official outlines, so it needs no internet and asks no map
  service. Streamlit's usage reports are switched off as well.
- **Network Overview** — average risk, highest-risk node, active alerts, and
  risk-by-node / risk-distribution charts.
- **Node Detail** — one node's readings, its six risk sub-scores, and a
  10-minute history.
- **AI Explainability** — which nodes the Isolation Forest flagged and why,
  plus the anomaly-score distribution.
- **Evidence & Validation** — run metadata, row counts, and the export commands.
- **Hardware Readiness** — live driver/device detection, with provenance
  derived from actual data, never from a library merely being importable.
- **Project Summary** — the problem, what is new, what works now and what comes next.
- **Real events** — committed hourly London event replays, separate from the live database.

Every panel carries its data source and a quality flag, which is the point: in
demo mode the badges read *Digital Twin (Demo)*, so nothing is passed off as a
real measurement. See it yourself from a clean clone:

```bash
python run.py --mode demo --scenario flood --judge-mode   # terminal 1
python -m streamlit run dashboard/app.py                  # terminal 2, opens http://localhost:8501
```

## What works right now

- 20 named Greater London nodes on a live risk map (an illustrative layout
  of well-known public landmarks — see `config/nodes.py`; no node marks a
  deployed sensor).
- Five demo scenarios: **normal, flood, heatwave, smog, storm**.
- 0–100 risk scores with **SAFE / MODERATE / WARNING / CRITICAL** levels.
- Explainable AI (Isolation Forest) + **mesh correlation** across adjacent nodes.
- Plain-English alerts with **community action playbooks**.
- An 8-tab Streamlit dashboard with **source + quality badges on every panel**.
- Reproducible **evidence export** (CSV + JSON) with a **data-source summary table**.
- `pytest` test suite and a **one-command judge validation** (`scripts/judge_validate.py`).
- Runs **fully offline, with no sensors**, on a Raspberry Pi 5.

### One command for judges

```bash
python scripts/judge_validate.py
```

Runs the smoke test, the full `pytest` suite, a normal demo cycle, a flood demo
cycle, and the evidence export, then prints a compact PASS/FAIL table you can
screenshot. Exit code is non-zero if anything fails.

### See it work in 30 seconds (no hardware, no internet)

```bash
python scripts/demo_tour.py
```

Runs one deterministic cycle of **all five scenarios** against an isolated
throwaway database and prints a per-scenario summary. Real observed output:

```
==============================================================================
  Climate Mesh - Demo Tour (deterministic, synthetic data, no hardware)
==============================================================================
  Scenario     Avg   Max  Worst node             Level     Alerts
------------------------------------------------------------------------------
  normal       0.0   0.2  River Wandle (Wandsworth) SAFE           0
  flood       41.0 100.0  Regent's Canal (Little Venice) CRITICAL       4
  heatwave    75.9 100.0  Brixton                CRITICAL      13
  smog        79.8  97.3  Stratford              CRITICAL      18
  storm       94.7 100.0  Brixton                CRITICAL      20
------------------------------------------------------------------------------
  Risk is 0-100. Every reading above is source=demo, is_simulated=True.
==============================================================================

  Sample explanation (flood, Regent's Canal (Little Venice)):
    Flood risk rising near Regent's Canal (Little Venice). Same trend seen across 3 nearby nodes. Risk score 100/100. Main contributors: critical water level (4.8 m). Supporting factor: very high humidity (99%). Supporting factor: falling pressure (996 hPa).

  RESULT: PASS (5/5 scenarios, deterministic, offline)
```

Normal conditions stay quiet; each emergency escalates the nodes its hazard
should hit — and every line self-labels as simulation.

## What is simulated vs real

| Mode | Data source | Internet? | Sensors? |
|------|-------------|-----------|----------|
| `simulation` | Realistic generated data (default) | No | No |
| `demo` | Deterministic, screenshot-stable data | No | No |
| `api` | **Live Open-Meteo** weather + air quality | Yes (falls back to simulation) | No |
| `hardware` | **Physical Vernier sensor** for one node, simulated mesh for the rest | No | Yes (falls back if absent) |
| `auto` | Detect hardware → else API → else simulation | Optional | Optional |

## What happens when physical sensors are added

The architecture is **sensor-ready**: every data source emits the *same* canonical
reading shape, so the risk engine, AI, dashboard, and database never change. When a
Vernier Go Direct Weather sensor is connected over USB, that node switches to
`source="hardware"` and its real readings are compared against the simulated/API
"digital twin" for the same location. See
[docs/hardware_integration_plan.md](docs/hardware_integration_plan.md).

## Leaf node (Raspberry Pi Pico 2 W)

A first low-cost physical node: a Pico W or Pico 2 W with an ultrasonic sensor
for standing-water depth and a tipping-bucket rain gauge, serving its latest
reading as JSON over Wi-Fi. The hub polls it (`python run.py --mode leaf`;
`--mode leaf-bench` puts it over the digital twin for a live demo, and `auto`
adds it when one is configured), checks every answer strictly, and lets it stand
in for one node. That node's water level is the larger of the leaf's rain,
through the same proxy the recorded-event replay uses, and its measured depth on
the site's own scale. It is labelled Physical Sensor only while a fresh, valid
answer is behind it. Wiring, flashing, calibration and a ruler check:
[docs/leaf_node.md](docs/leaf_node.md); the 3-minute judging demo:
[docs/leaf_node_demo.md](docs/leaf_node_demo.md).

**First real readings, 28 December 2026.** The software was written and tested with
stand-ins before the parts arrived; then the firmware ran on a real Pico 2 W without
a change. In a small box, empty and then with 0.9 and 1.9 cm of still water on a ruler,
the node's means of 8 readings were 0.00, 0.76 and 1.80 cm. One series was disturbed
while the water settled (1.1 to 7.4 cm at a depth of 1.9 cm) and was measured again.
This is a small indoor bench check, not an accuracy for a flood: nothing deeper, no moving water
and no rain has been measured, and the node is not in its box yet. All readings and
limits: [evidence/leaf-depth/2026-12-28](evidence/leaf-depth/2026-12-28/README.md).

<!-- PHOTOGRAPHS OF THE NODE GO HERE, two or three of them, files in docs/photos/.
     Before adding one: no people, no place that can be recognised, location data removed.
     Then take the three rows below out of this comment.
| The node on the bench | Sensor above the water, with the ruler | In its box |
|---|---|---|
| ![Pico 2 W with the ultrasonic sensor on the bench](docs/photos/node-bench.jpg) | ![The sensor above still water, a ruler beside it](docs/photos/node-water.jpg) | ![The node in its box](docs/photos/node-box.jpg) |
-->

**Weeks alone.** The leaf keeps a diary on its own flash memory, a line every five
minutes for up to 114 days, so it can stand outside with nobody asking. A computer
fetches the lines later (`scripts/leaf_collect.py`) and compares the rain with the
nearest official gauge (`scripts/leaf_compare.py`). This was tried under the real
MicroPython on a simulated flash chip, with the power cut at every step of a write; it
has not run on the real Pico yet, and there is no comparison yet. How to do it:
[docs/leaf_node.md](docs/leaf_node.md), step 9.

---

## Quick start (any computer)

**Prerequisites:** Python **3.11, 3.12 or 3.13** and `git`. The recorded-event
replay was verified on Python 3.11.2; the current suite passes on Python 3.11 and 3.13.
CI runs 3.11 (what Raspberry Pi OS Bookworm
ships) and 3.13 (what the Trixie-based release ships) on x86-64, plus 3.11 on
a 64-bit Arm runner that installs prebuilt wheels only. Nothing else is needed
— no compiler, database, solver, cloud account or API key. Every requirement
publishes a prebuilt wheel for Linux, Windows and macOS, so the install needs
no build toolchain, and the demo runs entirely offline. The recorded-event workflow targets Python 3.11+. The download is dominated by scikit-learn, pandas and
numpy.

> **Got this as a zip?** Unzip it and `cd` into the folder — skip the
> `git clone` line below. Everything else is identical.

```bash
git clone https://github.com/Leo-Y-Zhang/ClimateMesh.git
cd ClimateMesh

python3 -m venv .venv              # Windows: py -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install --upgrade pip
pip install -r requirements.txt

# Sanity check (no sensors / no internet needed)
python scripts/smoke_test.py
pytest
```

`pytest` is installed by `requirements.txt` — there is no separate dev-extras
step. One command runs everything a reviewer needs:

```bash
python scripts/judge_validate.py   # smoke test + all tests + 2 demo cycles + export
python scripts/evaluate.py         # detection and false-alarm rates vs a thresholds-only baseline
```

**One-click (Windows):** double-click **`start.bat`** — it installs deps, starts the
deterministic demo engine, and opens the dashboard automatically. Pick scenarios
from the sidebar. (Or run the two terminals manually below.)

**Run the demo — two terminals:**

```bash
# Terminal 1 — engine (best mode for screenshots/video)
python run.py --mode demo --scenario flood --judge-mode

# Terminal 2 — dashboard
python -m streamlit run dashboard/app.py
```

Then open the local Streamlit URL it prints (usually <http://localhost:8501>).

## Raspberry Pi 5 setup

```bash
sudo apt update
sudo apt install -y git python3-venv python3-pip
git clone https://github.com/Leo-Y-Zhang/ClimateMesh.git
cd ClimateMesh

# One-command setup (creates .venv, installs deps, runs smoke test)
./setup_pi.sh

# With a Vernier Go Direct Weather sensor on USB, starting at boot (no screen needed)
./setup_pi.sh --hardware --service
```

Or do it manually with the Quick start steps above. Physical sensors are **not**
required — the demo runs on simulation. `--hardware` installs the Vernier
driver, its `gdx` helper and the USB permission rule; `--service` starts the
engine and both dashboards at boot with nobody logged in. Add `--dry-run` to
see every step first. [docs/hardware_driver_setup.md](docs/hardware_driver_setup.md)
explains both and has a "sensor not detected" troubleshooting guide.

The dashboard has no login, so it listens on `127.0.0.1` only and is never put
on the LAN. To watch it from a laptop, forward the port over SSH:

```bash
ssh -L 8501:localhost:8501 pi@<host>
```

then open <http://localhost:8501> on the laptop.

If a page says that the database cannot be read, a power cut or a worn card has
damaged the file. Stop the engine, delete `data/climate_mesh.db` and start the
engine again; the page comes back by itself. Only the stored readings are lost,
and they are kept for half an hour anyway.

A page that covers itself with "This page may be wrong now" has lost the
dashboard for 30 seconds, for example because it was started again. Load the
page again.

## Street display on the Pi

The separate street display shows one site at a time: a large risk band and
score, its plain-English explanation, three numbered playbook actions, six
labelled sub-score bars ordered by severity, the stored AI and mesh multipliers,
and a ten-minute score trend. Neighbour chips show a short site name and score;
the header shows the rotation position, London time (GMT/BST), and the reading's
data-source badge. Demo and simulation remain labelled; readings or scores older than 30 seconds are replaced by
**No fresh data: is the engine running?**

From the repository directory, install the boot-to-display setup with:

```bash
./setup_pi.sh --kiosk
```

This does the normal setup, then enables two **systemd user** services: the
engine in `auto` mode and the street app on `127.0.0.1:8502`. Chromium opens at
desktop login under either Bookworm compositor (labwc or Wayfire), after waiting
up to 60 seconds for the app. Chromium must already be installed (`chromium-browser`
is preferred when present, otherwise `chromium`). The script prints these
commands for you to run yourself:

```bash
sudo raspi-config nonint do_boot_behaviour B4   # desktop with autologin
sudo raspi-config nonint do_blanking 1         # disable screen blanking
```

Reboot after configuring desktop autologin. No `loginctl enable-linger` is
needed. The setup can be rerun safely. Preview with `./setup_pi.sh --kiosk --dry-run`;
undo with `./setup_pi.sh --kiosk --uninstall` (also supports `--dry-run`). Uninstall
removes the managed autostart blocks and services, restoring replaced files.
It leaves the virtual environment and your desktop/blanking preferences intact.

For a manual launch alongside an already-running engine:

```bash
python -m streamlit run dashboard/street.py --server.port 8502
```

Open <http://127.0.0.1:8502>. Add `?node=REGENTS-CANAL` to pin a site,
`?palette=cb` for the existing colour-blind palette, `?theme=light` for bright
windows (dark is the default), or `?large=1` for larger type; combine options
with `&`. Otherwise the top three sites rotate every 8 seconds in score order; when all sites are SAFE, all rotate every 20 seconds.
The responsive layout supports **800×480**, **720×1280 portrait**, **1280×720**
and **1920×1080**, using one offline system font stack and tabular numerals.
Portrait puts actions immediately after the hero card. Short landscape screens
hide the sparkline and compact the drivers to keep the advice visible. Both
themes use AA-contrast text, including computed ink on every risk-band colour.
A thin progress bar shows the time until rotation; it stays still when the
browser requests reduced motion. Trends use stored risk scores, with guides at
the band boundaries; no score is recalculated. The main dashboard remains on
port 8501.

Optional screenshot generation: `python scripts/street_screenshots.py` runs an
isolated demo/judge engine and saves four `docs/screenshots/street-*-demo.png`
files. It skips cleanly if Playwright or its Chromium browser is unavailable;
neither is a project requirement.

## On-device evidence (pi_day)

On the Pi, inside the virtual environment, run:

```bash
python scripts/pi_day.py
```

This writes a Markdown report and matching JSON under
`evidence/pi-day/<UTC-date>-<UTC-time>-<hostname-hash8>`, one pair per run. It measures the platform, RAM,
SoC temperature before/after and throttling where available; times the full
test suite, CI benchmark, judge validation and hardware read; then runs the
engine in `auto` mode for 60 seconds and records the **actual DB sources** and
completed scoring rounds. Live cycle duration is explicitly unavailable because
the DB does not record it; the separate benchmark supplies measured cycle time.
`auto` may contact the live weather API, depending on hardware/network availability.
The full run invokes the suite in the test, benchmark and judge steps, matching
those tools' normal validation behavior.

Use `python scripts/pi_day.py --quick` to skip the full test suite everywhere
and the 60-second run. Quick judge validation marks its suite substep SKIPPED
and its own result PARTIAL. Every report step has a timed PASS, FAIL or SKIPPED
result with a reason, and failures do not prevent later steps running. The
hardware diagnostic's exact output is retained, including **REAL HARDWARE** or
**FALLBACK SIMULATION**; a successful diagnostic is not a claim of attached hardware.

Reports open with five measured summary lines and end with “Send this file
back”. Hostnames are hashed; usernames and home paths are scrubbed from captured
output. Reports stay on-device and are never uploaded. For offline fixture tests,
file paths can be overridden with `PI_DAY_MODEL_PATH`, `PI_DAY_OS_RELEASE_PATH`,
`PI_DAY_MEMINFO_PATH` and `PI_DAY_THERMAL_PATH` (the thermal override bypasses
`vcgencmd measure_temp`). Optional `--output-dir` changes the report directory.

## Field check and user test

**Outdoor sensor check.** On the Pi, `python scripts/field_check.py log --days 5` runs
the engine in hardware mode and keeps every reading of the physical sensor (`status`
and `stop` too; `log` again resumes). Afterwards,
`python scripts/field_check.py analyse --lat <lat> --lon <lon>` compares each hour with
the nearest official airport station (METAR, measured) and Open-Meteo (modelled)
against targets fixed in advance. The report and figure never contain the location.
Protocol, targets and limits: [docs/field_check.md](docs/field_check.md).

**Real-user test kit.** [docs/user_test/](docs/user_test/) has a one-page facilitator
script and observation form, as Markdown and print-ready PDF, and a guide to turning
what you see into one change, written up honestly. Participants are recorded by role
only, with no recordings.

## Run commands

```bash
python run.py --mode simulation                         # offline, default
python run.py --mode demo --scenario normal             # deterministic demo
python run.py --mode demo --scenario flood   --judge-mode
python run.py --mode demo --scenario heatwave --judge-mode
python run.py --mode demo --scenario smog    --judge-mode
python run.py --mode demo --scenario storm   --judge-mode
python run.py --mode api                                # live Open-Meteo data
python run.py --mode hardware                           # physical sensor (falls back)
python run.py --mode auto                               # detect hardware/API/sim
python run.py --mode demo --scenario flood --once       # one cycle, for CI
python run.py --mode api --ai-training historical       # train AI on real ERA5 archive
```

The `--ai-training` flag selects the anomaly model's training data:
`synthetic` (default, offline), `historical` (real Open-Meteo ERA5 archive), or
`auto` (historical with a deterministic synthetic fallback when offline).

Scenarios can also be switched live from the dashboard sidebar while the engine
runs — in every mode, `--judge-mode` included (judge mode freezes the simulation
clock so each scenario shows the same deterministic frame; it does not lock the
picker). In `simulation` mode, `--judge-mode` switches to the same seeded
generator as `demo`, so "screenshot-stable" is exactly what you get.

## Replaying real London events

Recorded weather, air-quality and rainfall fixtures feed the production model, scoring,
mesh and SQLite alert path offline. The **Real events** tab includes three original
events, four 2023 weeks, four 2024 weeks and the four 2025 test weeks, all at 20 nodes.
Readings retain `source="archive"`, `quality_flag="estimated"`, `is_simulated=True`.

**Round 3 (current).** Smog is scored on the **UK Daily Air Quality Index**, computed
with Defra's published breakpoints and averaging periods from hourly pollutant
concentrations (ozone 8-hour, NO2 hourly, PM2.5 and PM10 24-hour running means; SO2
hourly, the closest the data allow to Defra's 15-minute mean). Low (1-3) adds nothing,
Moderate (4-6) is MODERATE, High (7-9) WARNING, Very High (10) CRITICAL. Supporting
factors, the AI and the mesh together may now raise a node **at most one band** above
its driving hazard's own band, and the explanation says when that cap applied.
Everything else (cold and other curves, thresholds, AI formula, mesh, cooldown) is
unchanged. The full method, protocol and limitations are in the
[report](docs/replay_report.md).

Development data (the events and the 2023 and 2024 weeks, all seen before) went into
round 3. The 2025 test weeks (first full Monday-Sunday week of March, June, September
and December) were fixed, and the fifteen files that read, score, replay and compare
the recorded weeks were hashed into [round-3-lock.json](evidence/replay/round-3-lock.json),
committed and pushed
(GitHub recorded 2026-12-16 00:14:55 UTC) before any 2025 data were fetched. Each cell
is **alert-hours / node episodes / London-wide episodes**:

| Weeks | Round 2 | Round 3 |
|---|---:|---:|
| 2023 (development) | 4185 / 816 / 46 | 1601 / 302 / 20 |
| 2024 (development for round 3) | 1992 / 384 / 29 | 147 / 29 / 2 |
| **2025 (locked test)** | 1839 / 359 / 30 | **595 / 108 / 13** |

Round 2's 2025 row is the unchanged round-2 code run on the same fixtures, for context.
Round 3's 2025 alerts are cold 478 hours, flood 61 (one wet day, 3 September), smog 28
and sensor-check 28. No round-3 alert anywhere has a driving hazard that is SAFE on
its own (round 2 had 228 such alerts in development). **Worse:** cold is untouched by
round 3 and is now most of what remains; March 2025 cold alerts rose 97 → 372 as hours
that round 2 had labelled smog became cold, and March still alerts in its first six
hours (116). The gauge-fed PUTNEY flood now first warns at 17:00, not 16:00.

**Round 3.1** aligns the gauge-fed replay's hours with the grid's. EA stamps the end
of each 15-minute reading and an Open-Meteo hour holds the hour before its label, so
each reading now joins the hour it closes (the rain-gap study's rule, imported).
Putney Heath's wettest hour is **31.29 mm**, not the 33.24 mm reported before, against
1.5 mm in the PUTNEY node's grid cell in that same hour. The PUTNEY timeline keeps its
hours (WARNING 17:00, CRITICAL 19:00) with slightly higher scores. Every replay that
uses no gauges, including the four locked 2025 weeks, is byte-identical, and every
replay is byte-identical on Python 3.11 and 3.13 (the rain-since-midnight sum is now
exactly rounded). The changes to two locked files are declared in
[round-3.1-amendment.json](evidence/replay/round-3.1-amendment.json) and checked by the
lock test ([report](docs/replay_report.md#round-31-gauge-hour-alignment)).

**Checked against measured air quality.** For every replayed day, London's measured
UK index (the highest of ten Defra AURN monitoring sites, background and roadside,
scored with the same rules; [measured-daqi.json](evidence/replay/measured-daqi.json))
was compared with whether any node raised a smog alert:

| Days | Measured Moderate or worse | Round 2: hits / misses / false alarms | Round 3: hits / misses / false alarms |
|---|---:|---:|---:|
| 60 development | 12 | 12 / 0 / 30 | 6 / 6 / 0 |
| 28 in 2025 | 4 | 4 / 0 / 11 | 1 / 3 / 1 |

Round 3 removed almost all false alarms and alerted on every measured High day in
development (4 of 4), but it misses many Moderate days (9 of 12; those nine were index 4-5),
which by design reach WARNING only when another factor adds a band. Monitors are points, the model
input is an 11 km grid and the nodes are illustrative, so these counts describe these
windows only.

The fixtures were also found to carry UTC hour labels in summer windows (Open-Meteo
applies the offset in force when data are requested), so summer replay times run an
hour early; round 3 leaves this unchanged and the report explains it. Synthetic
evaluation: quiet frames stay 0/30 false alarms, stuck-sensor false flood alerts stay
0/90 for the full system, and full-system 90 % detection still first occurs at
intensity 1.00 (0.50: 35.0 % → 31.7 %, 0.70: 50.8 % → 70.0 %).

**Earlier rounds** (kept in [round-2/](evidence/replay/round-2/), [round-1/](evidence/replay/round-1/)
and [as-found/](evidence/replay/as-found/)): round 1 made humidity supporting only and
aligned training and serving; round 2 made pressure supporting only. Original events,
**as found → round 1 → round 2 → round 3**:

| Original replay | First-six alerts | Event-hazard alert-hours | London episodes, all types |
|---|---:|---:|---:|
| flood-2021-07-12-gauges | 117 → 0 → 0 → 0 | 306 → 20 → 20 → 20 | 4 → 3 → 3 → 2 |
| flood-2021-07-12-grid | 119 → 0 → 0 → 0 | 306 → 4 → 4 → 5 | 4 → 5 → 5 → 2 |
| heat-2022-07-19-grid | 0 → 0 → 0 → 0 | 399 → 396 → 396 → 391 | 8 → 8 → 8 → 4 |
| storm-2022-02-18-grid | 23 → 2 → 0 → 0 | 232 → 220 → 129 → 101 | 2 → 1 → 2 → 1 |

The heat peak (38.0°C, labelled 2022-07-19 12:00) and Eunice sustained-wind peak
(19.38 m/s, labelled 2022-02-18 12:00) still raise CRITICAL 100.0 at CAMDEN.

```bash
# Network: fetch/recheck public fixtures (ignores retrieved_utc only):
python scripts/fetch_history.py
python scripts/fetch_history.py --check

# Offline replay, evidence tables and presentation figures:
python scripts/replay_event.py --all
python scripts/calibration_report.py
python scripts/replay_figures.py
python scripts/reproduce_as_found.py --out out/as-found-check
python scripts/reproduce_round2.py --out out/round-2-check
python scripts/check_measured_daqi.py             # recounts the measured comparison
python scripts/check_measured_daqi.py --download  # and labels all 88 days again from UK-AIR (24 MB)
python -m streamlit run dashboard/app.py
```

`scripts/measured_daqi.py` made the measured comparison and is kept byte for byte by the round-3
lock. **Do not run it now:** UK-AIR has withdrawn the 2021-2025 CSVs it downloads, and without them
it overwrites the evidence with 0 labelled days. The check above never writes the evidence and
reads the RData files UK-AIR still publishes; on 22 December 2026 they gave the same label for
all 88 days.

Replay JSON uses compact sorted keys and LF; the recorded weeks and preserved stages
use deterministic `.json.gz` with zero timestamp and no embedded filename. All
readers accept plain or gzip JSON; the complete alert CSV is gzip too. Evidence is
**11,916,575 bytes (11.92 MB)**, under 12 MB. All sixteen round-3 replay outputs are
byte-identical across two runs with different `PYTHONHASHSEED`. The round-2 outputs
reproduce byte for byte from commit `4c1f4b0` on today's fixtures, and the as-found
baseline (commit `d856c4e`, plus a self-contained source snapshot) reproduces all twelve
of its replays without Git.

**Limitations:** gridded reanalysis smooths local rainfall; nearby nodes can share
a cell, so mesh agreement is dependent evidence. Water is a rainfall proxy, not
measured depth. Only two all-Good gauges qualify within 3 km; the UTC gauge request
gives the first hour one of its four quarter-hours, a partial sum rather than dryness. Wind
uses sustained speed, not gusts. Training uses one central weather location. Air
quality is the UK index computed from modelled concentrations, not an official
reading. The only independent labels are for smog, on 88 days. This is
retrospective evidence, not a forecast or field validation. Source URLs, retrieval
times, licences and attributions remain in each fixture.

**Rain-gap study ([docs/rain_gap.md](docs/rain_gap.md)):** a protocol fixed before the data were fetched compared 33 EA gauges with the ECMWF IFS 9 km grid over 2021-2025. When a gauge measured at least 20 mm in an hour, the grid cell showed under 5 mm in 12 of 14 gauge-hours; the disagreement also runs the other way.

## Screenshots

Captured in **demo / judge mode** (flood scenario unless stated). Air quality is
the UK index (for example "3 of 10 (Low)") with Defra's health advice. Every panel self-labels its data source — here **Digital Twin
(Demo)** — so nothing is passed off as a real measurement. The full set,
including the terminal evidence, is in [`docs/screenshots/`](docs/screenshots/).

| | |
|---|---|
| **Live Map (flood)** — the river nodes lead; the ring is the place the message is about, the strong links are the neighbours that agree | **Live Map (heatwave)** — after clicking *Heatwave* in the sidebar: the built-up nodes light up instead of the river nodes |
| ![Live Map, flood, demo data](docs/screenshots/live-map-flood-demo.png) | ![Live Map, heatwave, demo data](docs/screenshots/live-map-heatwave-demo.png) |
| **Network Overview** — fleet risk, highest node, active alerts, risk-by-node and distribution charts | **Node Detail** — Regent's Canal: readings, provenance badges, the plain-English *Why:* line and the six sub-scores |
| ![Network Overview, flood, demo data](docs/screenshots/network-overview-flood-demo.png) | ![Node Detail, flood, demo data](docs/screenshots/node-detail-flood-demo.png) |
| **AI Explainability** — which nodes the Isolation Forest flagged and why | **Hardware Readiness** — honest "no physical sensor detected" state |
| ![AI Explainability, flood, demo data](docs/screenshots/ai-explainability-flood-demo.png) | ![Hardware Readiness, demo data](docs/screenshots/hardware-readiness-flood-demo.png) |
| **Evidence & Validation** — run metadata, row counts, export commands | **Project Summary** — the problem, what is new, what works now and what comes next |
| ![Evidence and Validation, demo data](docs/screenshots/evidence-validation-flood-demo.png) | ![Project Summary](docs/screenshots/project-summary-flood-demo.png) |
| **Network Overview after clicking *Heatwave* in the sidebar** — live scenario switching | **`python scripts/judge_validate.py`** — the one-command PASS table |
| ![Network Overview, heatwave, demo data](docs/screenshots/network-overview-heatwave-demo.png) | ![judge_validate.py terminal output](docs/screenshots/terminal-judge_validate.png) |

Terminal evidence for `demo_tour.py`, `pytest`, `smoke_test.py` and
`test_hardware_read.py` (FALLBACK SIMULATION, no sensor attached) is in the
same folder.

### What the screenshots show (and how to retake them)

The dashboard's 8 tabs are all screenshot-worthy — see
[docs/evidence_checklist.md](docs/evidence_checklist.md). In short:
**Live Map** (risk-coloured London nodes), **Network Overview** (KPIs + charts),
**Node Detail** (per-node readings, source/quality badges, risk breakdown), **AI
Explainability**, **Evidence & Validation**, **Hardware Readiness**, **Project
Summary**, and **Real events**. Every panel carries a small bordered text badge for provenance — **Physical Sensor**, **Live
API**, **Digital Twin (Demo)**, **Offline Simulation** or **Recorded (archive)** — plus a quality
badge (ok · estimated · stale · missing), so each shot self-labels its
data source. Two terminal screenshots round out the evidence:

- `python scripts/judge_validate.py` → the compact PASS/FAIL validation table.
- `python scripts/test_hardware_read.py` → **REAL HARDWARE** vs **FALLBACK
  SIMULATION** proof for the physical node path.

---

## Architecture

Every data source emits the **same canonical reading**, which flows through one
pipeline into SQLite (the message bus) and out to the dashboard, alerts, and
evidence export:

```mermaid
flowchart TD
    HW["Physical Sensor<br/>(Vernier GDX-WTHR)"]
    API["Live API<br/>(Open-Meteo)"]
    DT["Digital Twin (Demo)<br/>+ Offline Simulation"]

    HW --> CR["Canonical reading<br/>(one fixed shape + source + quality_flag)"]
    API --> CR
    DT --> CR

    CR --> DB[("SQLite (WAL)<br/>message bus")]
    DB --> AI["AI anomaly model<br/>(Isolation Forest)"]
    DB --> RE["Risk engine<br/>6 sub-scores → 0–100<br/>× AI × mesh correlation"]
    AI --> RE
    RE --> DASH["Streamlit dashboard<br/>(8 tabs, source/quality badges)"]
    RE --> ALERT["Alerts + community<br/>action playbooks"]
    DASH --> EV["Evidence export<br/>(CSV + JSON + source table)"]
    ALERT --> EV
```

<details><summary>Text fallback (if Mermaid doesn't render)</summary>

```
Sensor / API / Digital-Twin → canonical reading → SQLite
   → AI anomaly model + risk engine → dashboard → alert/playbook → evidence export
```

</details>

## File structure

```
ClimateMesh/
  run.py                     # launcher: modes, scenarios, judge-mode, --once
  config/nodes.py            # 20 named London nodes + mesh neighbour map
  sensors/
    base.py                  # canonical reading shape + adapter base class
    daqi.py                  # UK Daily Air Quality Index from pollutant concentrations (Defra rules)
    simulated_adapter.py     # offline / demo data
    api_adapter.py           # live Open-Meteo data (falls back if offline)
    vernier_adapter.py       # physical Vernier sensor (falls back if absent)
    hardware_status.py       # sensor detection (never crashes)
  simulation/
    engine.py                # data generation: daily cycle, noise, scenarios
    scenarios.py             # flood / heatwave / smog / storm deltas
  ai/anomaly_model.py        # explainable Isolation Forest
  backend/
    risk_engine.py           # explainable scoring + mesh correlation + alerts
    playbooks.py             # community action playbooks per hazard
  data/database.py           # SQLite storage (readings, risk, alerts, runs)
  dashboard/app.py           # 8-tab Streamlit dashboard
  dashboard/risk_map.py      # the Live Map, one SVG for both themes (pure, unit-tested)
  dashboard/basemap.json     # outline of London and its waterways, from scripts/build_basemap.py
  dashboard/badges.py        # provenance + quality badge wording (pure, unit-tested)
  data/sensor_config.json    # optional: which node the physical sensor represents
  scripts/
    judge_validate.py        # ONE command: smoke + pytest + demos + export + table
    demo_tour.py             # ONE command: all 5 scenarios, deterministic summary table
    test_hardware_read.py    # safe one-shot Vernier read: REAL HARDWARE vs FALLBACK
    reset_demo_db.py         # wipe DB to a clean state
    export_evidence.py       # CSV + JSON evidence export + source-count table
    run_validation.py        # one-command pass/fail validation
    smoke_test.py            # fast end-to-end check
    pi_benchmark.py          # measures cycle time + memory on this machine, prints a sentence
    measured_daqi.py         # made the smog alert vs measured UK index comparison (locked; do not rerun)
    check_measured_daqi.py   # checks that comparison again and never writes it
  tests/                     # pytest suite
  docs/                      # hardware driver setup, integration plan, evidence checklist, screenshots
```

## Known limitations (honest by design)

We label exactly what this is and is not, so judges never have to guess. What it promises,
the rules the code keeps and what could go wrong are on one page: [PRINCIPLES.md](PRINCIPLES.md).

- **The node layout is illustrative.** The 20 demo nodes sit at well-known
  Greater London public landmarks, chosen to exercise the environment types
  the layout uses (river, residential, urban, park) and the mesh-neighbour logic (`config/nodes.py`). They are not deployment
  sites, and no reading in this repository was measured at any of them.
- **One physical node, only when connected.** Hardware support is implemented and
  tested end to end with a stand-in device object that mimics Vernier's helper
  (`tests/test_hardware_stand_in_device.py`; see `sensors/vernier_adapter.py`,
  `docs/hardware_driver_setup.md`), but **not yet validated against a physical
  device**. A node emits `source="hardware"` **only** after a Vernier device
  actually opens and is read. With no device attached, that node falls back to
  clearly-labelled simulation (`quality_flag="missing"`). Verify with
  `python scripts/test_hardware_read.py`.
- **Hardware mode never measures air quality or water level.** The GDX-WTHR senses
  temperature, humidity, wind and pressure only — it does **not** sense air quality
  or water level. In `hardware` mode those two channels are conservative
  placeholders (air quality: UK index 2, Low), so the whole reading is flagged
  `quality_flag="estimated"` (never `"ok"`): a `hardware`/`ok` label must never
  cover a non-measured channel.
- **Air quality is the UK Daily Air Quality Index, estimated.** In `api` and
  recorded modes it is computed with Defra's breakpoints and averaging periods
  from modelled (CAMS) pollutant concentrations, with an hourly SO2 mean standing
  in for Defra's 15-minute mean. It is flagged `estimated` and is not an official
  Defra reading; see `sensors/daqi.py` for the sources.
- **API water level is a proxy, not a river gauge.** In `api`/historical modes the
  `water_level` channel is derived from precipitation, so it is flagged
  `quality_flag="estimated"` — it is an indicator, not a measured gauge reading.
- **Emergency scenarios are simulated for safe judging.** Flood / heatwave / smog /
  storm apply calibrated deltas **in simulation and demo modes only**
  (`simulation/engine.py`). In `api`/`hardware` modes the live values are shown
  **unmodified** — the scenario is recorded as a label (`scenario="observed"`),
  not applied as a delta. The scenarios are labelled demo / digital-twin, never
  real events, and never overwrite real values with invented ones silently.
- **The AI is anomaly *support*, not an official warning.** The Isolation Forest
  flags unusual combinations to escalate risk and explain *why*; it is a
  decision-support signal, not an accredited meteorological warning system.

## Safety & privacy

- **No personal data.** The system stores environmental measurements only —
  no names, accounts, cameras, microphones, or location tracking of people.
- **Local-first.** Everything runs on the local machine/Pi; nothing is
  uploaded anywhere. The only outbound calls are the *optional* `api` /
  `historical` modes fetching public Open-Meteo weather data (no API key, no
  account), and they fall back to offline simulation.
- **Not an official warning system.** Alerts are decision support for a
  community; they advise practical low-risk actions and always defer to
  official emergency guidance.
- **Safe demos.** Emergency scenarios are simulated and labelled as such —
  judging never depends on (or misrepresents) a real emergency.

## How the AI works

`ai/anomaly_model.py` trains an **Isolation Forest** with two honest, selectable
training paths (`run.py --ai-training ...`):

- **`synthetic` (default):** 2000 deterministic synthetic *normal* samples — no
  internet, used by CI, the smoke test, and `--once`. Fully reproducible.
- **`historical` / `auto`:** ~30 days of **real** hourly Open-Meteo *archive*
  (ERA5) weather + air quality (pollutant concentrations turned into the UK
  index exactly as serving does) for one representative central-London point
  (the CENTRAL-LDN node), replicated for every environment water baseline with
  rainfall accumulated since local midnight. The first fetch is
  cached to `ai/_archive_cache.json`, so repeat runs train offline. If the
  archive is unreachable it **falls back deterministically to synthetic** and
  records that as `training_mode = "synthetic_fallback"` — synthetic data is
  never silently presented as historical.

The active `training_mode` is recorded in the run metadata, shown on the
dashboard's **AI Explainability** tab, and printed when training. For each
reading the model returns an anomaly score (0–1), whether it is anomalous, and
the channels deviating most from the **fitted** baseline. Unlike fixed
thresholds, it flags an unusual **combination** of values *before* any single
channel crosses a hard limit. A confirmed anomaly multiplies a node's risk by up
to **1.5×** (measured range 1.25×–1.36×).

## How the risk score works

For each node the engine computes four 0–100 hazard sub-scores — temperature,
air quality, water level and wind — plus supporting humidity and pressure. Air
quality is the UK Daily Air Quality Index: Low (1-3) scores 0, Moderate (4-6)
30-50, High (7-9) 60-73.3 and Very High (10) 80, so Defra's band and ours agree.
The worst hazard plus 20% of the remaining terms forms the 0–100 **base score**.
Humidity and pressure never select the hazard or lead its factor ordering;
explanations show them as support. Wind selects a storm. Temperature is two-sided: frost is a **cold**
hazard with its own playbook. It then applies:

- **AI multiplier** (design ceiling 1.5×; measured range 1.25×–1.36× once the
  Isolation Forest confirms an anomaly, and exactly 1.0× otherwise), and
- **Mesh multiplier** (1.2×) when **2+ adjacent nodes** show the same trend — a
  single spike is trusted less than a correlated regional event.

Together, supporting terms and both multipliers may raise a node **at most one
band** above the band its driving hazard reaches on its own: a SAFE hazard can
never alert, a MODERATE one reaches at most WARNING, and only a hazard already at
WARNING can become CRITICAL. The explanation says when this cap applied.

| Score | Level | Meaning |
|------:|-------|---------|
| 0–30  | SAFE | Within normal baseline |
| 30–60 | MODERATE | One factor drifting; advisory |
| 60–80 | WARNING | Confirmed anomaly on a node / correlated moderate readings |
| 80–100 | CRITICAL | Correlated anomaly across adjacent nodes |

Example alert (from the deterministic flood demo):
> *Flood risk rising near Regent's Canal (Little Venice). Same trend seen across
> 3 nearby nodes. Risk score 100/100. Main contributors: critical water level
> (4.8 m). Supporting factor: very high humidity (99%). Supporting factor:
> falling pressure (996 hPa).*
> **Suggested actions:** check and clear nearby drains and gullies; look for
> standing water on low paths and at the doors; check the way out is clear and
> move valuables off the ground floor.

## How to export evidence

```bash
# After running a demo for a little while:
python scripts/export_evidence.py
# -> evidence/readings.csv, risk_scores.csv, alerts.csv, source_summary.csv, run_summary.json
```

Each row keeps its `source` and `quality_flag`, so simulated/API/hardware data is
never confused. See [docs/evidence_checklist.md](docs/evidence_checklist.md).

## Troubleshooting

- **Dashboard says "No data yet"** → start the engine in another terminal:
  `python run.py --mode demo --scenario flood --judge-mode`.
- **`api` mode shows a fallback note** → no internet; it automatically uses
  simulation. This is expected and clearly labelled.
- **`pytest: command not found`** → use `python -m pytest`.
- **Reset everything** → `python scripts/reset_demo_db.py`.

## Strengths

What Climate Mesh does well: an **evidence mode** for reproducible judging,
**explainable alerts**, a **sensor-ready-without-sensors** pipeline, **community
action playbooks**, **mesh correlation**, a **local digital twin**, and
**offline-first** operation.

## Tests

```bash
python scripts/judge_validate.py     # one command: smoke + pytest + demos + export
python scripts/demo_tour.py          # one command: all 5 scenarios, deterministic
pytest                               # the full unit-test suite
python scripts/smoke_test.py
python scripts/run_validation.py --mode demo --scenario flood
python scripts/test_hardware_read.py # REAL HARDWARE vs FALLBACK SIMULATION
python scripts/pi_benchmark.py       # cycle time, training time, peak memory on this machine
```

## Roadmap

In priority order — each item is *not done yet* until it is moved into the
sections above with evidence:

1. **Validate one physical node.** Read a real Vernier GDX-WTHR through the
   existing adapter and compare it against the digital twin for the same
   location (`scripts/test_hardware_read.py` is the entry point).
2. **Calibrate against history.** Use the evidence export to compare risk
   scores with recorded local flood/heat events, and tune thresholds from
   data instead of by hand.
3. **Physical mesh links.** Two or more real Pi nodes exchanging readings
   (Wi-Fi first, LoRa later) so mesh correlation runs across actual devices.
4. **Node cost pack.** A priced, tested bill of materials for a minimal
   community node — published only once a real node has run on it.

## Credits

Built by a team of two.

## Licence

MIT; the copyright notice is in [LICENSE](LICENSE). Anyone may run,
study, copy and adapt it, with attribution. The outline of London and its waterways in
`dashboard/basemap.json` contains OS data and National Statistics data © Crown copyright and
database right 2026, under the Open Government Licence v3.0.
