# Recorded replay: as found → round 1 → round 2 → round 3

Round 3 scores smog on the UK Daily Air Quality Index (DAQI) and bounds escalation to one band. On the development data (the three events and the 2023 and 2024 weeks, all seen before) 2024 alert-hours fall **1,992 → 147** and 2023 **4,185 → 1,601**, and no alert is left whose driving hazard is SAFE. The 2025 test weeks were fixed and the code locked and pushed before any 2025 data were fetched; on them round 3 raises **595 alert-hours, 108 node episodes and 13 London-wide episodes** (the unchanged round-2 code on the same weeks: 1,839 / 359 / 30). Against London's measured DAQI from ten Defra monitoring sites, round 3 has **no Low-day smog alert in development and one in 2025**, but it **misses many Moderate days** (6 of the 8 in development and 3 of the 4 in 2025; all 4 High days were caught). Cold alerts near 0 °C, which round 3 did not touch, are now the bulk of what remains. [Round 3.1](#round-31-gauge-hour-alignment) then aligned the gauge-fed flood replay's hours with the grid's (Putney Heath's wettest hour is 31.29 mm, not 33.24 mm); every other output is byte-identical. The sections after round 3.1 keep the earlier rounds' record as it was reported.

## Round 3: the UK air-quality index and one-band escalation

### What changed, and why

**Smog on the UK index.** Round 2's smog sub-score came from Open-Meteo's European AQI multiplied by 2.5 onto a 0–500 scale and started counting at 50 (EAQI 20, "Fair"), so ordinary London air fed smog, and the European index is far stricter than the UK's: at the central node on 3 March 2025 the modelled European AQI reached 85 ("very poor") at 18:00 while the UK index stayed at 3 (Low) all day, and London's measured UK index that day was also 3. Round 3 computes the DAQI from hourly pollutant concentrations with Defra's published rules ([sensors/daqi.py](../sensors/daqi.py)): breakpoints and averaging periods from [UK-AIR](https://uk-air.defra.gov.uk/air-pollution/daqi?view=more-info) (one tab per pollutant; checked 15 December 2026), and the rounding and data-capture rules from Defra's 2013 [implementation note](https://uk-air.defra.gov.uk/assets/documents/reports/cat14/1304251155_Update_on_Implementation_of_the_DAQI_April_2013_Final.pdf): ozone as a running 8-hour mean, NO2 as the hourly mean, PM2.5 and PM10 as 24-hour running means (Defra's "latest 24 hour running mean for the current day"), SO2 as the hourly mean because the data hold no 15-minute means, each mean needing 75 % of its hours, the concentration rounded half up once, and the highest pollutant index setting the overall index. Every breakpoint edge of every pollutant is a test.

The canonical `air_quality` channel now carries that whole index, 1–10, end to end: the live adapter asks Open-Meteo for hourly `pm10, pm2_5, nitrogen_dioxide, ozone, sulphur_dioxide` with `past_days=1` and scores the current hour without forecast hours; the archive adapter and both AI training paths compute the same index from stored concentrations; `make_reading` rounds it and refuses anything off the 1–10 scale, so a value on the retired 0–500 scale fails loudly. The simulation's air-quality baselines and scenario deltas are re-expressed in index points so each demo node lands in the band it reached before (smog urban air Very High, heatwave urban air Moderate). Explanations use Defra's band words ("High air pollution (air quality index 8 of 10)"), smog explanations quote the government's health advice for the band reached, Node Detail shows the band with that advice, and the smog playbook follows it ([gov.uk health advice](https://www.gov.uk/government/publications/health-effects-of-air-pollution/health-advice-for-the-daily-air-quality-index-daqi)).

| UK index | Defra band | Smog sub-score | Climate Mesh band of the sub-score alone |
|---|---|---|---|
| 1, 2, 3 | Low | 0 (adds no supporting term) | SAFE |
| 4, 5, 6 | Moderate | 30, 40, 50 | MODERATE |
| 7, 8, 9 | High | 60, 66.7, 73.3 | WARNING |
| 10 | Very High | 80 | CRITICAL |

Each band's first index sits on the matching threshold and each step moves an equal share through the band, so the official band and the Climate Mesh band of the smog sub-score always agree. This is an estimate made with Defra's rules from modelled concentrations (CAMS, via Open-Meteo, roughly 11 km cells), not an official Defra reading, and every such reading stays `quality_flag="estimated"`.

**Bounded escalation.** In round 2 the supporting terms (20 % of the other sub-scores) and the AI (up to ×1.5) and mesh (×1.2) multipliers could lift a moderate or even SAFE hazard into WARNING or CRITICAL: BRIXTON reached CRITICAL cold 82.3 at 0.1 °C from a temperature sub-score of 49.2. Round 3 lets those three together raise a node at most **one band** above the band its driving hazard sub-score reaches alone: a SAFE hazard at most MODERATE (no alert), MODERATE at most WARNING, WARNING may become CRITICAL. The cap only lowers a score, to the top of the permitted band (59.9 or 79.9), and the explanation says so ("Capped at WARNING: supporting factors, the AI and the mesh may raise a hazard at most one band above its own level (MODERATE)."). The AI still only amplifies and the sensor-check damping is unchanged; their tests still pass, and a sweep of 300 random meshes checks the cap.

**Unchanged, and said so.** The temperature (heat and cold), water, wind, humidity and pressure curves, the bands and thresholds, the AI multiplier formula, contamination 0.05, 120 trees, random state 42, the mesh multipliers (1.2 and 0.75) and 6 km radius, the 900-second cooldown, the episode rules, the water proxy and the training windows are as in round 2. Two things moved only because the channel's units moved: the synthetic AI training draws air quality as a whole index (mean 2.1, spread 0.6, matching the development training windows, where 70 % of hours are index 2), and the simulation's air-quality numbers are in index points.

### Data, and a timing finding

Every fixture gained a `pollutants` block: hourly concentrations for the 20 nodes from one whole day before the window (24 lead-in hours, so every scored hour's 24-hour mean is complete) and for the training window with the same lead-in. `fetch_history.py --add-pollutants` added them to the eleven existing fixtures without touching any existing key; it also fetched the European AQI alongside and required it to equal the stored arrays hour for hour, which proves the new concentrations line up with the data the earlier stages used. There are no missing concentrations; the 20 nodes fall in 9 distinct air-quality cells. With unchanged inputs, the round-2 code at commit `4c1f4b0` reproduces all twelve preserved round-2 outputs byte for byte ([scripts/reproduce_round2.py](../scripts/reproduce_round2.py)), and the as-found snapshot reproduces its twelve, as before.

Checking the time axis found a pre-existing problem that round 3 leaves alone, so that the comparison stays clean: **Open-Meteo applies the London offset in force on the day of the request to the whole series**, not each date's own offset. All fixtures were fetched while the UK was on GMT, so their hour labels are UTC. In the summer windows (the July 2021 flood, the July 2022 heat, the June and September weeks) the replay's "London time" therefore runs one hour early: the heat peak labelled 12:00 is 13:00 BST, and "rain since midnight" resets at 01:00 BST. A request for 12 July 2021 with `timezone=Europe/London` returns exactly the `timezone=UTC` values. Fixing this changes timing, water proxies and training windows, so it is left for its own round. The measured-label comparison below uses GMT days on both sides, which is what both data sets actually carry.

### Protocol

Round 3 was built and checked on development data only. Then [round-3-lock.json](../evidence/replay/round-3-lock.json) recorded the policy, the SHA-256 of the fifteen files that read, score, replay and compare the recorded weeks (adapters, the DAQI module, AI, risk engine, mesh and node map, alert storage, replay and episode counting, the fetch, report, reproduction and measured-comparison scripts; the simulated and hardware adapters, which the replay never runs, are not among them), the test rule (first full Monday–Sunday week of March, June, September and December 2025: **3–9 March, 2–8 June, 1–7 September, 1–7 December**), the runs planned afterwards and the development results already seen. It was committed (`dd9f2c3`) and pushed; GitHub recorded the push at **2026-12-16 00:14:55 UTC** ([lock-push.txt](../evidence/replay/checks/lock-push.txt)). Only then were the four weeks added to `EVENTS` (the one change the lock permits), fetched (00:15 UTC), scored by round 3, and scored by the unchanged round-2 code for context. [tests/test_round3_lock.py](../tests/test_round3_lock.py) checks every locked file and that the four `EVENTS` lines are the only difference. No scoring, model, adapter or comparison change followed; the 2025 results are as measured.

### Development results

Each cell is **alert-hours / node episodes / London-wide episodes**, round 2 → round 3.

| Window | Round 2 | Round 3 | Delivered types, round 2 → round 3 |
|---|---|---|---|
| flood-2021-07-12-gauges | 44 / 13 / 3 | 33 / 6 / 2 | flood 20 → 20; sensor-check 24 → 13 |
| flood-2021-07-12 | 36 / 12 / 5 | 22 / 7 / 2 | flood 4 → 5; sensor-check 32 → 17 |
| heat-2022-07-19 | 491 / 103 / 8 | 452 / 78 / 4 | heatwave 396 → 391; smog 91 → 61; sensor-check 4 → 0 |
| storm-2022-02-18 | 129 / 21 / 2 | 101 / 20 / 1 | storm 129 → 101 |
| 2023-03-06 | 1715 / 331 / 21 | 996 / 100 / 7 | cold 1018 → 957; smog 647 → 0; risk 3 → 0; sensor-check 47 → 39 |
| 2023-06-05 | 524 / 81 / 5 | 210 / 60 / 4 | smog 524 → 197; heatwave 0 → 13 |
| 2023-09-04 | 1428 / 294 / 10 | 255 / 103 / 7 | smog 1370 → 51; heatwave 58 → 204 |
| 2023-12-04 | 518 / 110 / 10 | 140 / 39 / 2 | smog 438 → 0; cold 77 → 140; sensor-check 3 → 0 |
| 2024-03-04 | 1070 / 211 / 15 | 142 / 24 / 1 | smog 933 → 0; cold 137 → 142 |
| 2024-06-03 | 41 / 15 / 1 | 0 / 0 / 0 | smog 41 → 0 |
| 2024-09-02 | 501 / 110 / 9 | 0 / 0 / 0 | smog 501 → 0 |
| 2024-12-02 | 380 / 48 / 4 | 5 / 5 / 1 | smog 380 → 0; cold 0 → 5 |
| **2023 total** | **4185 / 816 / 46** | **1601 / 302 / 20** | |
| **2024 total** | **1992 / 384 / 29** | **147 / 29 / 2** | |

Alerts whose driving hazard alone is SAFE (sub-score below 30) fall to **zero** everywhere (round 2: 21 in Eunice, 197 in 2023, 10 in 2024). The remaining smog alerts sit at index 4–6 and are all ozone in hot spells (18–19 July 2022, 10–11 June 2023, 7 and 9 September 2023), which the measured data confirm below. The heat and Eunice peaks still raise CRITICAL 100 at CAMDEN (38.0 °C; 19.38 m/s). Remaining storm alerts occur at winds of 13.1–19.4 m/s (round 2: from 11.2 m/s).

**Worse or no better.** Cold is untouched: 2023 cold alert-hours are **1,095 → 1,097** and 2024 **137 → 147**, at −3.6 to 2.4 °C, and March 2023 still raises **118** alerts in its first six hours (2024: **108**). A temperature sub-score near 49 at 0 °C is MODERATE on its own, and one band of escalation from the supporting terms and multipliers still reaches WARNING; the cap only stops CRITICAL (387 alerts capped in March 2023). September 2023 heat alerts rise **58 → 204** (29.0–31.5 °C, all WARNING from a MODERATE hazard) because smog no longer outranks temperature there. June 2023 gains 13 heat alerts the same way. The gauge-fed PUTNEY flood first warns at **17:00 instead of 16:00** (CRITICAL at 19:00 instead of 18:00): at 16:00 both rounds see a water sub-score of 46.8, but round 2's 67.3 came from AI ×1.27 and a small European-AQI term; the forest trained on the UK index does not flag that hour, so it stays MODERATE 51.8 (with round 3.1's aligned gauge hours: the same hours, scores 56.1, 73.1 and 90.9; [below](#round-31-gauge-hour-alignment)). Its grid variant peaks at SAFE 19.2 (round 2: MODERATE 53.4); it never reaches WARNING in either round. Full-window AI firing is 37.17 %, 22.80 %, 28.18 % and 5.95 % in 2023 and 3.90 %, 0.36 %, 11.85 % and 13.10 % in 2024.

### The locked 2025 result

Scored once, after the push, and reported as measured. Round 2 is the unchanged round-2 code on the same fixtures, for context only. Each cell is **alert-hours / node episodes / London-wide episodes**.

| 2025 week | Round 2 (context) | Round 3 (locked) |
|---|---|---|
| 3–9 March | 1178 / 213 / 13 | 400 / 65 / 6 |
| 2–8 June | 19 / 3 / 1 | 18 / 3 / 1 |
| 1–7 September | 89 / 20 / 7 | 70 / 12 / 3 |
| 1–7 December | 553 / 123 / 9 | 107 / 28 / 3 |
| **Total** | **1839 / 359 / 30** | **595 / 108 / 13** |

| Round 3 by delivered type | Hours / node episodes / London episodes | Round 2 on the same weeks |
|---|---|---|
| cold | 478 / 86 / 6 | 203 / 45 / 3 |
| flood | 61 / 8 / 1 | 68 / 9 / 1 |
| smog | 28 / 6 / 2 | 1539 / 297 / 22 |
| sensor-check | 28 / 8 / 4 | 29 / 8 / 4 |

- **Cold, March:** 372 alert-hours at −1.6 to 2.3 °C (round 2: 97), 116 of them in the first six hours. 265 of them were smog alerts in round 2; with Low air, temperature becomes the driver. Every one is WARNING from a MODERATE cold hazard, and 182 were capped from CRITICAL. December: 106 cold alert-hours on 4–5 December at −0.6 to 2.2 °C (round 2: 106).
- **Smog:** 28 alert-hours, all PM2.5 at index 4–5: one node-hour at 23:00 on 3 March and 27 on 4 March 11:00–17:00. Round 2 raised 1,539.
- **Flood, 3 September:** 61 alert-hours (44 CRITICAL) at six nodes (four river nodes, Hyde Park and Putney) after 18–26 mm of grid rain that day, water proxy up to 4.84 m. No gauge or river level was checked; the proxy is not a measured depth.
- **June:** 18 sensor-checks on 7 June, underlying flood (rain-driven proxies of 2.9–3.6 m at single nodes without agreeing neighbours).
- 62 of the 595 alerts meet the hazard-alone rule (sub-score ≥60), 533 are one-band escalations from a MODERATE hazard, none from a SAFE one. AI firing is 32.74 %, 18.39 %, 13.84 % and 16.10 % (round 2: 24.70 %, 19.76 %, 11.93 %, 7.38 %), and 78 of the 120 node-hours in March's first six hours (round 2: 35).

### Measured UK index: an independent check

Labels come from hourly measurements at ten London sites of Defra's Automatic Urban and Rural Network, downloaded as UK-AIR per-site yearly CSVs (for example `CLL2_2024.csv`; UK-AIR has since withdrawn the 2021-2025 files, and on 22 December 2026 the RData files it still publishes gave the same label for all 88 days and, on Python 3.11, the same index for all 850 site-days: `scripts/check_measured_daqi.py --download`. On 3.12 and later one site-day differs, not its day: Bexley's PM10 mean for 7 September 2024 is exactly 16.5, which the plain sum in `sensors/daqi.py` puts just below on 3.11) under the Open Government Licence v3.0 (contains public sector information, Crown copyright, Defra via uk-air.defra.gov.uk). Urban background: CLL2 London Bloomsbury, KC1 London N. Kensington, HORS London Westminster, HG4 London Haringey Priory Park South, HP1 London Honor Oak Park, TED2 London Teddington Bushy Park; suburban background: BEX London Bexley; roadside (UK-AIR "Urban Traffic"): MY1 London Marylebone Road, CA1 Camden Kerbside, SK5 Southwark A2 Old Kent Road. All 50 site-year files used (2021–2025) were available and every value used is ratified. Each site-day gets Defra's retrospective daily index from the same module (daily PM means needing 18 of 24 hours, the day's highest hourly NO2 and SO2, the day's highest 8-hour ozone mean), and London's index for the day is the highest site index (9 or 10 sites had data every day). A day counts as a Climate Mesh smog alert day if any node delivered a smog alert in any hour of that date. Both labels and the method were fixed before 2025 was fetched; the primary label is the task's, **Moderate or worse**; the secondary, **High or worse**, is where the index alone reaches WARNING. [scripts/measured_daqi.py](../scripts/measured_daqi.py) reproduces [measured-daqi.json](../evidence/replay/measured-daqi.json), which keeps every day, every site's index and driver, and the SHA-256 and supply date of each CSV (the CSVs themselves, about 56 MB, stay out of git).

Hit rate = labelled days alerted / labelled days. False-alarm ratio = alert days below the label / alert days. False-alarm rate = alert days below the label / days below the label. "Model input" treats a day as positive when the modelled index fed to any node reached the label, before any alert logic.

| Days | Label (all sites) | Labelled days | Round 2 alert days: hits / misses / false alarms | Round 3 alert days: hits / misses / false alarms | Round 3 hit rate; false-alarm ratio; false-alarm rate | Model input: hits / misses / false alarms |
|---|---|---|---|---|---|---|
| Development, 60 | Moderate or worse | 12 | 42: 12 / 0 / 30 | 6: 6 / 6 / 0 | 0.50; 0.00; 0.00 | 11 / 1 / 0 |
| Development, 60 | High or worse | 4 | 42: 4 / 0 / 38 | 6: 4 / 0 / 2 | 1.00; 0.33; 0.04 | 0 / 4 / 0 |
| 2025, 28 | Moderate or worse | 4 | 15: 4 / 0 / 11 | 2: 1 / 3 / 1 | 0.25; 0.50; 0.04 | 3 / 1 / 1 |
| 2025, 28 | High or worse | 0 | 15: 0 / 0 / 15 | 2: 0 / 0 / 2 | none; 1.00; 0.07 | 0 / 0 / 0 |

Round 2's hit rate was 1.00 because it alerted on 42 of 60 development days and 15 of 28 test days, mostly in Low air: its false-alarm ratio was 0.71 (development) and 0.73 (2025). Round 3 alerted on every measured High day in development (four ozone days) and on no development Low day. In 2025 it caught one of the four Moderate days (4 March) and alerted on one Low day (one node-hour late on 3 March). Its misses are Moderate days at index 4–5: in development the modelled index did reach Moderate on 11 of the 12, but a Moderate index is MODERATE on its own and becomes a WARNING only when other factors add a band, which by design is not guaranteed. Defra's advice for Moderate is that most people need not change their activities. The missed 2025 Moderate days were particle episodes (5, 6 and 9 March), seen mainly at roadside sites, with Bexley, North Kensington and Honor Oak Park also Moderate on one day each; with background sites only, 2025 has two labelled days and round 3 catches neither (two false alarms: 3 and 4 March were Low at background sites). In development the background-only label gives the same counts as all sites. The modelled index never reached High (its peak was 6 on ozone days measured at 7), which is a limit of the 11 km input, not of the scoring.

Caveats: point monitors against an 11 km modelled grid, and roadside sites that see street-level NO2 and particles no grid cell resolves; illustrative nodes, not monitor locations; a London day label is the highest of up to ten sites, a stricter bar than any single node; Climate Mesh scores a running current-hour index while measured days use Defra's daily means, as Defra requires for retrospective use; the counts rest on 16 Moderate-or-worse days in all, so they describe these windows, not a general skill. A sensor-check is not counted as a smog alert.

### Synthetic evaluation, demo tour and ablation

On the same seeded synthetic frames: quiet false alarms stay **0/30** in every configuration, stuck-sensor false flood alerts stay **90/90** for sub-scores and AI alone and **0/90** for the full system, and full-intensity detection stays **120/120**. Full-system 90 % detection still first occurs at **1.00** intensity; by intensity it changes **0.50: 35.0 % → 31.7 %** (worse) and **0.70: 50.8 % → 70.0 %**, the rest unchanged (0.40: 25.0 %, 0.60: 50.0 %, 0.80 and 0.90: 75.0 %). AI alone now first reaches 90 % at 0.70 (round 2: 0.80); sub-scores alone stay at 0.80.

| Demo scenario | Round 2 average / maximum / alerts | Round 3 |
|---|---|---|
| normal | 3.9 / 11.4 / 0 | 0.0 / 0.2 / 0 |
| flood | 44.2 / 100.0 / 4 | 41.0 / 100.0 / 4 |
| heatwave | 78.8 / 100.0 / 12 | 75.9 / 100.0 / 13 |
| smog | 82.7 / 100.0 / 15 | 79.8 / 97.3 / 18 |
| storm | 98.1 / 100.0 / 20 | 94.7 / 100.0 / 20 |

Normal falls to 0.0 because Low air no longer adds a supporting term. Full-system bands (ablation) change heatwave **C11 W1 M8 → C8 W5 M7**, smog **C12 W3 M5 → C12 W6 M2** and storm **C19 W1 → C15 W5**: in the storm frame, nodes whose wind alone is MODERATE stop at WARNING. HYDE-PARK in the flood frame is now capped at MODERATE 59.9 (a SAFE flood hazard of 25.2), and LEWISHAM in the heatwave frame at WARNING 79.9 (round 2: CRITICAL 99.5).

### Remaining limitations

Cold alerts near 0 °C are now the largest share of what remains, in every cold week, and round 3 did not change the cold curve; whether a MODERATE cold hazard should alert at all is the obvious next question, to be answered on development data and tested on a fresh year. Many Moderate smog days are missed by design, and the modelled index underestimates peak ozone and roadside particles. The UK index here is computed from modelled concentrations with an hourly SO2 stand-in, so it is an estimate, not an official reading. The fixture timing issue above shifts summer windows by an hour. There is still no truth set for flood, cold or storm alerts; the measured check covers smog only, on 88 days. The files in the evidence directory, the later rain-gap study included, are **11,916,575 bytes (11.92 MB)**, under the 12,000,000-byte limit.

### Round-3 commands

Outputs are under [checks/](../evidence/replay/checks/), listed in [commands.json](../evidence/replay/checks/commands.json).

```bash
python scripts/fetch_history.py --add-pollutants            # existing fixtures; no existing key changes
python scripts/reproduce_round2.py --out out/round-2-check   # round 2 byte for byte on the new fixtures
python scripts/reproduce_as_found.py --out out/as-found-check
PYTHONHASHSEED=1 python scripts/replay_event.py --all --out out/replay-seed-1
PYTHONHASHSEED=987654 python scripts/replay_event.py --all --out out/replay-seed-987654
python scripts/calibration_report.py
python scripts/check_measured_daqi.py --download             # checks the measured comparison; never writes it
python scripts/replay_figures.py
python scripts/evaluate.py
python scripts/demo_tour.py
python -m pytest -q
# After the lock was pushed, for 2025 only:
python scripts/fetch_history.py --event holdout-2025-03-03   # and 06-02, 09-01, 12-01
python scripts/replay_event.py --event holdout-2025-03-03    # and the other three weeks
python scripts/reproduce_round2.py --out out/round-2-2025 --extra holdout-2025-03-03 \
    --extra holdout-2025-06-02 --extra holdout-2025-09-01 --extra holdout-2025-12-01
```

## Round 3.1: gauge-hour alignment

**What was wrong.** The rain-gap study ([rain_gap.md](rain_gap.md)) found that the gauge-fed replay put each Environment Agency 15-minute reading into the London clock hour in which its timestamp fell. EA stamps the *end* of each quarter, and an Open-Meteo hour labelled H holds the rain of the hour before H, so that bucket ran 45 minutes late against the hour it was labelled. Because the fixtures' hour labels are UTC (the timing finding above), in the July 2021 flood each gauge hour in fact began 15 minutes before the grid hour it replaced: the two errors partly cancelled, which is why the timeline below barely moves.

**The fix.** `local_gauge_hours` in `simulation/replay.py` now imports the rain-gap study's rule (`hour_end_for_stamp` in `scripts/rain_gap.py`): each reading joins the hour it closes, labelled in UTC like the grid, so a gauge hour replaces exactly the grid hour it stands in for. The label premise was re-checked at source: Open-Meteo's PUTNEY cell for 12 July 2021, requested with `timezone=UTC`, matches the fixture's 24 hourly values exactly, and the same values moved to true BST labels do not. The UTC-day EA request now gives the first hour one of its four quarter-hours (before, that hour was empty) and leaves three quarter-hours (23:15 to 23:45 UTC) outside the window.

**An exact rain sum.** The aligned hours put PUTNEY's rain since midnight at exactly 5.05 mm at 15:00, and there a plain float sum gave a water level of 0.654 m on Python 3.11 but 0.653 m on Python 3.12 and later, which sum floats with compensation; CI's Python 3.13 job could not reproduce the committed output. `sensors/history_adapter.py` now sums with `math.fsum`, which is exactly rounded on every version. On Python 3.11 that changes this one value to 0.653 and nothing else, and every replay output is now byte-identical on Python 3.11 and 3.13.

**Putney Heath.** Its wettest hour is **31.29 mm** (the hour ending 16:00 UTC, 16:00 to 17:00 BST); the replay previously reported 33.24 mm. All 23 complete hours now equal the rain-gap study's table exactly ([test](../tests/test_gauge_hour_alignment.py)). In the same hour the replay grid's PUTNEY cell holds **1.5 mm**, and the 9 km cell that contains the gauge 1.0 mm (rain-gap study). The window total is 47.22 mm (was 47.21), with 0.03 mm outside it (was 0.04); the requested UTC day is still 47.25 mm. Wanstead → ILFORD peaks at 3.0 mm (was 2.6) in the same hour as before.

**Outcome.** The gauge-fed PUTNEY timeline keeps its hours: MODERATE at 16:00 (**51.8 → 56.1**, water sub-score 46.8 → 51.1), first WARNING at 17:00 (**71.9 → 73.1**), first CRITICAL at 19:00 (**89.9 → 90.9**), peak CRITICAL 100.0 at 23:00. Alerts by type (flood 20, sensor-check 13), alert-hours (33), episodes (6 per node, 2 London-wide), AI firing (79/480) and the damped nodes are unchanged, and the calibration summary, held-out alert list, feature diagnostics and ablation regenerate byte-identical. Two figures change: the [flood hero](../evidence/replay/figures/flood-2021-07-12-hero.png) and [all gauges](../evidence/replay/figures/flood-2021-07-12-all-gauges.png).

**Unchanged.** Every replay without gauges: all 15 grid outputs (the three events, the eight 2023 and 2024 development weeks and the four locked 2025 test weeks) are byte-identical before and after, with their sha256 listed in [checks/round-3.1-gauge-hours.txt](../evidence/replay/checks/round-3.1-gauge-hours.txt), and all 16 outputs are byte-identical between Python 3.11 and 3.13. The as-found, round-1 and round-2 evidence is untouched, and the as-found and round-2 reproductions still pass byte for byte (12 and 16 replays).

**The lock.** `simulation/replay.py` and `sensors/history_adapter.py` are two of the fifteen files that [round-3-lock.json](../evidence/replay/round-3-lock.json) pins, and the lock permits no later change except the four 2025 EVENTS lines. This amendment is outside that permission, so it is declared rather than hidden: [round-3.1-amendment.json](../evidence/replay/round-3.1-amendment.json) records its text replacements (six and two), the reason and the scope, and the lock file is unchanged. [tests/test_round3_lock.py](../tests/test_round3_lock.py) reverses exactly those replacements and requires each locked sha256, so nothing else in either file can have changed; the files at the lock commit `dd9f2c3` have those hashes. The 2025 result was scored before the amendment, and its outputs are byte-identical after it.

**Still open.** In summer windows the replay's time axis is UTC labelled as London time (the timing finding above). Gauge and grid now share that axis, so their alignment is exact, but summer clock times in the replay still read one hour early. Fixing the axis is its own round, and the gauge labels must move with it; a test pins the premise that the flood grid was fetched on GMT. Until then the replay figures label their time axis as UTC, which is what it is.

### Round-3.1 commands

Output tails and hashes are in [checks/round-3.1-gauge-hours.txt](../evidence/replay/checks/round-3.1-gauge-hours.txt).

```bash
python scripts/replay_event.py --all --out out/before    # main at 2078150, before the change
python scripts/replay_event.py --all --out out/after     # after; sha256 of all 16 outputs compared
python scripts/replay_event.py --all --out out/py313     # the same on Python 3.13: byte-identical
python scripts/replay_event.py --event flood-2021-07-12 --variant gauges
python scripts/calibration_report.py                      # no output changed
python scripts/replay_figures.py                          # hero and all-gauges figures changed
python scripts/reproduce_round2.py --out out/round-2-check
python scripts/reproduce_as_found.py --out out/as-found-check
python -m pytest -q
```

## Rounds 1 and 2: the record as reported then

Everything below is round 2's report, unchanged except for links to its command logs, which moved to [round-2/checks/](../evidence/replay/round-2/checks/) with its outputs ([round-2/](../evidence/replay/round-2/)). "Final" there means round 2.

Round 2 makes barometric pressure a supporting factor, with wind selecting storms. It meets the three-event first-six-hour zero-alert regression target and retains the recorded heat and Eunice peaks. It does **not** establish accurate operational calibration: the untouched 2024 weeks still produce **1,992 alert-hours, 384 node episodes and 29 London-wide episodes**, and **1,987** alerts have a driving hazard sub-score below WARNING. The 2023 development totals are **7,691 → 4,681 → 4,185 alert-hours**, **1,305 → 816 → 816 node episodes**, and **74 → 48 → 46 London-wide episodes**. Some individual episode and hazard counts worsen.

### Method, stages and the untouched year

The three original events and four 2023 weeks are development evidence. Round 1 had already inspected the 2023 outcomes; they are no longer an unbiased test. The fresh test rule was fixed before round 2: the first full Monday–Sunday week of March, June, September and December 2024, specifically **4–10 March, 3–9 June, 2–8 September and 2–8 December**. Every week contains 168 hourly samples at all 20 illustrative nodes (3,360 node-hours), fitted on its own preceding 30 London local dates (720 hours). All eleven fixtures were fetched or rechecked with `scripts/fetch_history.py`; the final `--check` reports all unchanged.

The round-2 scoring and feature-path hashes were saved in [round-2-lock.json](../evidence/replay/round-2-lock.json) before running the 2024 scores. Events and 2023 replays ran first, focused production regressions passed, then 2024 ran last. No scoring, model, or adapter changes followed inspection of 2024 results. Fetching the raw 2024 fixtures preceded scoring; they were not used to select changes. The 2024 comparisons below are reported as measured, including poor results.

**As found** means humidity and pressure could select hazards, with hourly-rain urban-only training water and training `surface_pressure`. **Round 1** removed humidity from hazard selection and aligned historical water proxies, environments, sea-level pressure and local midnight. **Round 2** only removes pressure from hazard selection. Smog mapping (EAQI ×2.5), cold curve, all sub-score curves, bands, thresholds, AI multiplier formula, contamination 0.05, 120 trees, random state 42, mesh multipliers and 6 km radius are unchanged in round 2. Synthetic training is unchanged.

The adapter, model, risk engine, mesh, SQL alert and cooldown paths run offline in a private in-memory database. One cycle uses each sample's UTC clock; the 900-second cooldown expires between sampled hours. These are sampled alert-hours, not inferred three-second alerts. “Quiet hours” always means the first six recorded hours, a fixed diagnostic slice rather than an independently established benign-weather label.

### Preserved baseline and reproduction

All three stages retain complete per-hour scores. Round-1 payloads were preserved before editing. As-found observations and scores were preserved, with storage converted to compact deterministic gzip and derived summary diagnostics added. The original raw-file hash manifest remains alongside a new manifest of current stored bytes.

So that nobody needs the project's Git history to check the baseline, a self-contained [source snapshot](../evidence/replay/as-found/source.tar.gz) restores the original humidity hazard selection and archive matrix conversion using the available round-1 sources. All **eight existing as-found replay payloads reproduce byte for byte** after the same compact serialization/reporting enrichment. This verifies behavioral restoration on the preserved inputs; it does not claim recovery of the missing Git source object. The restored source then generated the four 2024 as-found comparisons using identical test observations and fetched training `surface_pressure`. Final fitting uses the simultaneously fetched `pressure_msl`. All **twelve** baseline outputs now reproduce offline without Git history or network. Existing baseline artifacts are never overwritten by reproduction.

### Round 1: evidence and changes

Humidity was eligible to be the worst term and label a flood: RH 95% gave `humidity_sub=55`. AI and mesh could amplify routine damp nights into CRITICAL flood alerts. Training water used 0.20 m plus hourly rain ×0.05, while serving used each environment's baseline and rain accumulated since London midnight. Training used surface rather than sea-level pressure (median paired difference 1.9–2.0 hPa). These were clear training/serving mismatches.

Round 1 made humidity secondary only, shared the running-total water helper across archive/live/replay, represented all five supported environments in training, sliced training at London day boundaries and requested `pressure_msl`. Live rainfall excludes future forecast hours and rejects missing elapsed rain. Its cache schema invalidates the old historical matrix. Flood quiet-hour alerts fell **119 → 0 grid**, **117 → 0 gauges**; quiet AI flags fell **92 → 0 grid**, **88 → 0 gauges**. The four quiet river nodes, previously all flagged, have proxy levels 1.00–1.72 m that are now normal to the preceding-month model.

Training humidity and pressure prevalence were measured from the existing windows **before the round-2 scoring edit**:

| Existing window | RH ≥85% /720 | pressure_msl ≤1000 hPa /720 |
|---|---|---|
| flood-2021-07-12 | 307 (42.64%) | 14 (1.94%) |
| heat-2022-07-19 | 118 (16.39%) | 0 (0.00%) |
| storm-2022-02-18 | 374 (51.94%) | 50 (6.94%) |
| holdout-2023-03-06 | 400 (55.56%) | 0 (0.00%) |
| holdout-2023-06-05 | 228 (31.67%) | 0 (0.00%) |
| holdout-2023-09-04 | 282 (39.17%) | 0 (0.00%) |
| holdout-2023-12-04 | 494 (68.61%) | 125 (17.36%) |

### Round 2: pressure, episodes and AI audit

Round-1 2023 storm alerts numbered **1,504**, with median wind **4.49 m/s** and pressure **981.1–1000.5 hPa**. Those pressure-selected labels motivated the narrowly scoped second change.

Pressure now contributes **only through the existing 20% secondary term**. It cannot be `worst`, choose `dominant_hazard`, lead the factor ranking or select storm agreement. Wind drives a storm. Explanations show pressure alongside humidity as support, including SAFE readings. The regression at 950 hPa with all other channels calm stays SAFE and labels no storm. No live cooldown, notification or episode-suppression behavior changed.

A **node episode** is a maximal consecutive hourly run delivering the same alert type to one node. A nonalert hour, hazard change, missing hour or missing node breaks it. A **London-wide episode**, independently per hazard, continues while at least one node alerts in consecutive hours, even if the alerting node changes. `sensor-check` is its own delivered type; its underlying hazard remains in the alert listing for diagnosis. Week totals sum these independent per-hazard runs, so simultaneous different hazards count separately. Runs cannot bridge the gaps between quarterly windows. These are readable notification units, not independently adjudicated weather incidents. Every replay summary includes alert-hours, both episode totals, by-hazard counts and AI rates. The CSV includes stable node/London episode IDs and start flags; summing start flags recovers the summary totals. A hand-built regression covers handoffs, hazard switches, dry gaps and missing samples.

AI firing means `is_anomaly=True`, divided by **all** node-hours, with the first six hours reported separately. The new replay rows expose the flag directly; on older payloads it is recovered exactly from `ai_multiplier>1` under the unchanged formula. The contamination parameter is a fitted-training quantile, not a promise that 5% of future data will fire.

The audit found **no remaining clear feature conversion mismatch**: feature order, °C, percent RH, m/s, hPa, EAQI conversion, environment water baselines/sensitivities, local midnight, and weather/air time axes agree. The database passes those same channels through. There are no synthetic node offsets in the historical adapter. Training remains one central archive location replicated across five environments, while serving uses 20 actual gridded locations; different spatial coverage and unknown future weather remain limitations, not a demonstrated unit or offset bug to patch. No further AI change was made.

There is measurable temporal distribution shift: in March 2023 training pressure spans 1010.7–1046.0 hPa versus 981.1–1011.6 in replay; **95.12%** of node-hours are outside that training range. June has **19.32%** of temperatures and **15.71%** of AQI outside fitted ranges. September has **29.46%** of temperatures and **47.05%** of AQI outside them. These checks do not explain every multivariate flag or establish weather truth. [Feature-range diagnostics](../evidence/replay/round-2/ai-feature-diagnostics.json) retain every window's ranges and outside shares. AI sees pressure as before, so routine lows can remain anomalous even though they no longer select a storm score.

Each cell below is **full-window flagged/total (share); quiet flagged/120 (share)**. Round-2 rates equal round 1 because the model and its inputs are unchanged:

| Window | As found | Round 1 | Round 2 |
|---|---|---|---|
| flood-2021-07-12-gauges | 440/480 (91.67%); 88/120 (73.33%) | 74/480 (15.42%); 0/120 (0.00%) | 74/480 (15.42%); 0/120 (0.00%) |
| flood-2021-07-12 | 452/480 (94.17%); 92/120 (76.67%) | 66/480 (13.75%); 0/120 (0.00%) | 66/480 (13.75%); 0/120 (0.00%) |
| heat-2022-07-19 | 797/960 (83.02%); 72/120 (60.00%) | 583/960 (60.73%); 0/120 (0.00%) | 583/960 (60.73%); 0/120 (0.00%) |
| storm-2022-02-18 | 436/480 (90.83%); 76/120 (63.33%) | 273/480 (56.88%); 2/120 (1.67%) | 273/480 (56.88%); 2/120 (1.67%) |
| holdout-2023-03-06 | 3128/3360 (93.10%); 83/120 (69.17%) | 1556/3360 (46.31%); 36/120 (30.00%) | 1556/3360 (46.31%); 36/120 (30.00%) |
| holdout-2023-06-05 | 2370/3360 (70.54%); 72/120 (60.00%) | 999/3360 (29.73%); 0/120 (0.00%) | 999/3360 (29.73%); 0/120 (0.00%) |
| holdout-2023-09-04 | 2638/3360 (78.51%); 85/120 (70.83%) | 1445/3360 (43.01%); 24/120 (20.00%) | 1445/3360 (43.01%); 24/120 (20.00%) |
| holdout-2023-12-04 | 2689/3360 (80.03%); 112/120 (93.33%) | 287/3360 (8.54%); 12/120 (10.00%) | 287/3360 (8.54%); 12/120 (10.00%) |
| holdout-2024-03-04 | 2379/3360 (70.80%); 74/120 (61.67%) | — | 96/3360 (2.86%); 1/120 (0.83%) |
| holdout-2024-06-03 | 2239/3360 (66.64%); 72/120 (60.00%) | — | 7/3360 (0.21%); 0/120 (0.00%) |
| holdout-2024-09-02 | 2956/3360 (87.98%); 72/120 (60.00%) | — | 727/3360 (21.64%); 5/120 (4.17%) |
| holdout-2024-12-02 | 2501/3360 (74.43%); 72/120 (60.00%) | — | 394/3360 (11.73%); 0/120 (0.00%) |

### Original events across all three stages

All sequences are **as found → round 1 → round 2**. Full-window peak scores remain **100.0 → 100.0 → 100.0** for every event/variant. The volume columns count all delivered types, including sensor-checks.

| Event / variant | Alert-hours | Node episodes | London episodes | Quiet alerts | Quiet peak | Event-hazard alerts |
|---|---|---|---|---|---|---|
| flood-2021-07-12-gauges | 310 → 44 → 44 | 48 → 13 → 13 | 4 → 3 → 3 | 117 → 0 → 0 | 99.1 → 28.1 → 28.1 | 306 → 20 → 20 |
| flood-2021-07-12 | 311 → 36 → 36 | 50 → 12 → 12 | 4 → 5 → 5 | 119 → 0 → 0 | 99.1 → 28.1 → 28.1 | 306 → 4 → 4 |
| heat-2022-07-19 | 546 → 491 → 491 | 115 → 103 → 103 | 8 → 8 → 8 | 0 → 0 → 0 | 59.7 → 45.6 → 45.6 | 399 → 396 → 396 |
| storm-2022-02-18 | 244 → 220 → 129 | 31 → 21 → 21 | 2 → 1 → 2 | 23 → 2 → 0 | 76.2 → 72.6 → 28.8 | 232 → 220 → 129 |

| Event / variant | As found delivered alerts | Round 1 | Round 2 |
|---|---|---|---|
| flood-2021-07-12-gauges | flood: 306; sensor-check: 4 | flood: 20; sensor-check: 24 | flood: 20; sensor-check: 24 |
| flood-2021-07-12 | flood: 306; sensor-check: 5 | flood: 4; sensor-check: 32 | flood: 4; sensor-check: 32 |
| heat-2022-07-19 | heatwave: 399; sensor-check: 5; smog: 142 | heatwave: 396; sensor-check: 4; smog: 91 | heatwave: 396; sensor-check: 4; smog: 91 |
| storm-2022-02-18 | flood: 12; storm: 232 | storm: 220 | storm: 129 |

The three events now have **zero quiet alerts**, including zero below-WARNING-hazard alerts. Eunice's two round-1 alerts at 05:00 (winds 9.71/9.94 m/s and pressure 995.8/996.0 hPa) disappear. Its quiet peak falls **76.2 → 72.6 → 28.8**. **Reduced coverage/fragmentation:** full-window storm alert-hours fall **232 → 220 → 129**, while London storm episodes change **1 → 1 → 2** (the as-found total of two also included a flood episode). The remaining storm alerts have median wind **14.84 m/s**, minimum **11.21**, maximum **19.38**; previously the round-1 median was **12.57**. Only two final storm alerts reach a wind sub-score of 60 alone. This is less alerting and more fragmentation, not evidence of better recall.

The recorded heat peak remains **38.0°C at CAMDEN, 2022-07-19 12:00 London time**, CRITICAL heatwave score **100.0**. The recorded Eunice sustained-wind peak remains **19.38 m/s at CAMDEN, 2022-02-18 12:00 London time**, CRITICAL storm score **100.0**. These are grid peaks, not national station records or forecasting skill.

Putney Heath is eligible within **1.410 km** of PUTNEY; Wanstead → ILFORD is the only other all-Good gauge within 3 km. Putney Heath records **47.25 mm** in the requested UTC day, **47.21 mm** within the available local replay window, and **33.24 mm at 16:00**; Mitcham records **2.22 mm**. PUTNEY's grid cell totals **16.0 mm**, Mitcham's nearest node cell **16.8 mm**. Holland Park's **59.4 mm** is shown but not substituted because its readings are not all Good. Pinner Cemetery has **96 Missing** readings and no measured total.

PUTNEY's 16:00 score is **82.7 → 67.3 → 67.3**, changing from CRITICAL to WARNING with partial corroboration. Both calibrated stages first reach CRITICAL at **18:00**, score **85.6**, partial, and peak at **19:00**, score **100.0**, partial. The grid variant's full-window PUTNEY peak is **95.0 → 53.4 → 53.4**, now MODERATE at **20:00**. This weaker first band remains pinned as measured; the localized gauge-fed flood is still detected without full mesh corroboration.

### 2023 development weeks: three-stage comparison

In this table each stage is **alert-hours / node episodes / London-wide episodes**.

| 2023 week | As found | Round 1 | Round 2 |
|---|---|---|---|
| 2023-03-06 | 2489 / 422 / 29 | 1968 / 282 / 19 | 1715 / 331 / 21 |
| 2023-06-05 | 678 / 142 / 8 | 524 / 81 / 5 | 524 / 81 / 5 |
| 2023-09-04 | 2242 / 417 / 19 | 1428 / 294 / 10 | 1428 / 294 / 10 |
| 2023-12-04 | 2282 / 324 / 18 | 761 / 159 / 14 | 518 / 110 / 10 |
| Total | 7691 / 1305 / 74 | 4681 / 816 / 48 | 4185 / 816 / 46 |

| 2023 week | Quiet alerts | Hazard-alone alerts | Below-WARNING hazard alerts |
|---|---|---|---|
| 2023-03-06 | 120 → 120 → 120 | 395 → 400 → 140 | 2094 → 1568 → 1575 |
| 2023-06-05 | 63 → 0 → 0 | 177 → 177 → 177 | 501 → 347 → 347 |
| 2023-09-04 | 117 → 31 → 31 | 150 → 150 → 150 | 2092 → 1278 → 1278 |
| 2023-12-04 | 67 → 1 → 0 | 0 → 0 → 0 | 2282 → 761 → 518 |

The fixed diagnostic calls an alert **hazard-alone** when the driving hazard sub-score is ≥60, otherwise **multiplier-dependent**. Secondary terms can already lift a base above WARNING, so the latter is not necessarily a literal dependence on a multiplier, nor a ground-truth false-alarm label. Flood uses water, never humidity; final storms use wind only. Historical stages retain their then-eligible max(wind, pressure), preserving the old counts. Sensor-check rows retain their underlying dominant hazard for this rule.

By delivered type, including increases hidden by the smaller totals:

| 2023 week | Type | As found | Round 1 | Round 2 |
|---|---|---|---|---|
| 2023-03-06 | cold | 320 | 513 | 1018 |
| 2023-03-06 | flood | 1437 | 0 | 0 |
| 2023-03-06 | risk | 0 | 0 | 3 |
| 2023-03-06 | sensor-check | 20 | 13 | 47 |
| 2023-03-06 | smog | 226 | 274 | 647 |
| 2023-03-06 | storm | 486 | 1168 | 0 |
| 2023-06-05 | flood | 173 | 0 | 0 |
| 2023-06-05 | smog | 505 | 524 | 524 |
| 2023-09-04 | flood | 793 | 0 | 0 |
| 2023-09-04 | heatwave | 60 | 58 | 58 |
| 2023-09-04 | sensor-check | 1 | 0 | 0 |
| 2023-09-04 | smog | 1388 | 1370 | 1370 |
| 2023-12-04 | cold | 0 | 77 | 77 |
| 2023-12-04 | flood | 1898 | 0 | 0 |
| 2023-12-04 | sensor-check | 1 | 3 | 3 |
| 2023-12-04 | smog | 104 | 345 | 438 |
| 2023-12-04 | storm | 279 | 336 | 0 |

**Worse:** March cold alerts rise **320 → 513 → 1,018**, smog **226 → 274 → 647**, and sensor-checks **20 → 13 → 47**. March's node episodes rise **282 → 331** and London episodes **19 → 21** from round 1, despite fewer alert-hours. Three generic `risk` alert-hours (one London episode) remain when supporting factors and low individual hazards combine. December smog rises **104 → 345 → 438**. June smog remains **505 → 524 → 524**. September heat alerts remain **60 → 58 → 58**. These changes include hazard relabelling as pressure stops dominating; no claim of improved correctness follows without truth labels.

Below-WARNING hazard alerts total **6,969 → 3,954 → 3,718**. The broad zero target still fails in every development week. March's first six hours still deliver **120 cold alerts**; September still delivers **31 smog alerts** there. September's grid temperature reaches **31.5°C** and its 58 heat alerts are all below the fixed sub-score rule; that is not proof that the real heatwave was absent.

### Untouched 2024 test-year result — reported as is

No round-1 2024 scores were generated: the predeclared comparison is as found versus final. Each cell is **alert-hours / node episodes / London-wide episodes**.

| Fixed Monday–Sunday week | As found | Final round 2 |
|---|---|---|
| 2024-03-04 | 2123 / 366 / 21 | 1070 / 211 / 15 |
| 2024-06-03 | 371 / 107 / 10 | 41 / 15 / 1 |
| 2024-09-02 | 1604 / 272 / 16 | 501 / 110 / 9 |
| 2024-12-02 | 1461 / 199 / 10 | 380 / 48 / 4 |
| Total | 5559 / 944 / 57 | 1992 / 384 / 29 |

All delivered hazards, with zero final counts shown explicitly; each cell again uses **hours / node episodes / London episodes**:

| 2024 week | Delivered hazard | As found | Final |
|---|---|---|---|
| 2024-03-04 | cold | 0 / 0 / 0 | 137 / 26 / 1 |
| 2024-03-04 | flood | 1424 / 167 / 8 | 0 / 0 / 0 |
| 2024-03-04 | sensor-check | 1 / 1 / 1 | 0 / 0 / 0 |
| 2024-03-04 | smog | 336 / 140 / 9 | 933 / 185 / 14 |
| 2024-03-04 | storm | 362 / 58 / 3 | 0 / 0 / 0 |
| 2024-06-03 | flood | 310 / 81 / 7 | 0 / 0 / 0 |
| 2024-06-03 | smog | 61 / 26 / 3 | 41 / 15 / 1 |
| 2024-09-02 | flood | 1465 / 207 / 11 | 0 / 0 / 0 |
| 2024-09-02 | smog | 139 / 65 / 5 | 501 / 110 / 9 |
| 2024-12-02 | flood | 754 / 105 / 5 | 0 / 0 / 0 |
| 2024-12-02 | sensor-check | 3 / 2 / 1 | 0 / 0 / 0 |
| 2024-12-02 | smog | 395 / 72 / 3 | 380 / 48 / 4 |
| 2024-12-02 | storm | 309 / 20 / 1 | 0 / 0 / 0 |

There are **no final flood, storm, heatwave, risk or sensor-check alerts** in the test weeks. Final cold totals **137 hours / 26 node episodes / 1 London episode**; smog totals **1,855 hours / 358 node episodes / 28 London episodes**. The final by-hazard episode counts, rather than the number of nodes or sampled hours, are the notification-scale result.

| 2024 week | Quiet alerts, as found → final | Hazard-alone, as found → final | Below-WARNING, as found → final |
|---|---|---|---|
| 2024-03-04 | 120 → 119 | 0 → 0 | 2123 → 1070 |
| 2024-06-03 | 91 → 0 | 0 → 0 | 371 → 41 |
| 2024-09-02 | 116 → 5 | 0 → 0 | 1604 → 501 |
| 2024-12-02 | 111 → 0 | 48 → 5 | 1413 → 375 |

**The calibration concern persists:** only **5/1,992** final alerts meet the hazard-alone rule; all five are December smog. March still raises **119 alerts in its first six hours**, September **5**, June/December zero. At 2024-03-04 00:00, BRIXTON raises CRITICAL cold **82.3** at **0.1°C**: temperature sub-score **49.2**, AQI sub-score **39.0**, humidity sub-score **58.0**, pressure sub-score **0**, AI **1.0**, mesh **1.2**. AI overfiring cannot explain that example: multiple moderate terms and the fixed mesh multiplier suffice.

**Worse than as found:** March smog rises **336 → 933** and cold **0 → 137**; September smog rises **139 → 501**. Other labels disappear, so smaller overall totals obscure these increases. No independent event labels establish whether these are appropriate warnings. Final test-year AI rates range **0.21%–21.64%**, with March **2.86%**, June **0.21%**, September **21.64%**, December **11.73%**. This unevenness also contradicts interpreting contamination 0.05 as a guaranteed future 5% rate.

### What drives the smog and cold alerts

The distributions below use **delivered smog/cold alerts**, excluding sensor-checks, at all alerting node-hours (not episode-weighted). Smog values are EAQI, reversing the unchanged ×2.5 conversion; archived raw EAQI is also retained directly in the CSV. No smog alert uses a missing-AQI fallback. Cold values are °C. Each row reports **minimum / 25th percentile / median / 75th percentile / maximum** for the final stage; all three stages' distributions are retained in the machine-readable summary.

| Week | Driver | Alert-hours | Min / P25 / median / P75 / max |
|---|---|---|---|
| 2023-03-06 | cold (°C) | 1018 | -3.6 / -0.9 / 1 / 1.9 / 3.5 |
| 2023-03-06 | smog (EAQI) | 647 | 31 / 42 / 47 / 50 / 70 |
| 2023-06-05 | smog (EAQI) | 524 | 42 / 53 / 65 / 71 / 79 |
| 2023-09-04 | smog (EAQI) | 1370 | 42 / 52 / 58 / 63 / 78 |
| 2023-12-04 | cold (°C) | 77 | -0.4 / 0.1 / 0.7 / 1.1 / 2.1 |
| 2023-12-04 | smog (EAQI) | 438 | 37 / 47 / 50 / 53 / 60 |
| 2024-03-04 | cold (°C) | 137 | -0.9 / -0.3 / 0.1 / 0.3 / 1.6 |
| 2024-03-04 | smog (EAQI) | 933 | 38 / 48 / 52 / 57 / 67 |
| 2024-06-03 | smog (EAQI) | 41 | 49 / 50 / 53 / 54 / 56 |
| 2024-09-02 | smog (EAQI) | 501 | 37 / 46 / 48 / 52 / 59 |
| 2024-12-02 | smog (EAQI) | 380 | 42 / 55 / 61 / 66 / 70 |

At 2024-09-08 23:00 HYDE-PARK reaches WARNING **60.0** with EAQI **37** (mapped AQI **92.5**, `aqi_sub=25.5`), RH **96%** (`humidity_sub=58`), pressure **1003.9 hPa** (`pressure_sub=12.8`), AI **1.26**, mesh **1.2**. This is a concrete moderate-air-quality warning under the protected scoring terms. March 2023's real cold snap remains in the data, but final cold alerts also extend to **3.5°C**. The unchanged curves and combined factors need external validation; no mapping, cold curve or multiplier was adjusted to improve these results.

[Every alert and episode marker](../evidence/replay/held-out-alerts.csv.gz) is retained as a gzip CSV: **24,108 rows** across the three 2023 stages and two 2024 stages. It includes version, week, local hour, node, delivered/underlying hazard, fixed class, all channels and sub-scores, raw EAQI, anomaly flag, multipliers, corroboration, hourly/running rain and both episode IDs/start flags. There is no filtering of unwanted results. [calibration-summary.json](../evidence/replay/round-2/calibration-summary.json) contains all counts, rates and distributions; each replay retains every nonalert row too.

### Synthetic evaluation, demo tour and ablation

All comparisons below use the same seeded synthetic data; the generator and model are unchanged. Quiet false-alarm frames remain **0/30 → 0/30 → 0/30** in every configuration. Stuck 9 m water-sensor false flood alerts remain **90/90** for sub-scores and AI alone and **0/90** for the full system. Full-intensity detection remains **120/120** in all configurations/stages.

**Worse than as found:** full-system 90% detection first occurs at **0.80 → 1.00 → 1.00** intensity; sub-scores and AI alone remain **0.80**. Full-system detection by intensity (all three stages):

| Intensity | As found | Round 1 | Round 2 |
|---|---|---|---|
| 0.10 | 0.0% | 0.0% | 0.0% |
| 0.20 | 0.0% | 0.0% | 0.0% |
| 0.30 | 0.0% | 0.0% | 0.0% |
| 0.40 | 25.0% | 25.0% | 25.0% |
| 0.50 | 35.0% | 35.0% | 35.0% |
| 0.60 | 50.0% | 50.0% | 50.0% |
| 0.70 | 61.7% | 50.8% | 50.8% |
| 0.80 | 100.0% | 75.0% | 75.0% |
| 0.90 | 100.0% | 75.0% | 75.0% |
| 1.00 | 100.0% | 100.0% | 100.0% |

Round 2 matches round 1 at intensity 0.70 (**50.8% → 50.8%** from its as-found **61.7%**); 0.80/0.90 stay **100.0% → 75.0% → 75.0%**. No claim of restored synthetic sensitivity is made. Sub-score/AI-only intensity curves remain unchanged; full text is retained for every stage.

Demo tour averages / maxima / alert counts:

| Scenario | As found | Round 1 | Round 2 |
|---|---|---|---|
| normal | 3.9 / 11.4 / 0 | 3.9 / 11.4 / 0 | 3.9 / 11.4 / 0 |
| flood | 50.8 / 100.0 / 10 | 43.0 / 100.0 / 4 | 44.2 / 100.0 / 4 |
| heatwave | 78.8 / 100.0 / 12 | 78.8 / 100.0 / 12 | 78.8 / 100.0 / 12 |
| smog | 82.7 / 100.0 / 15 | 82.7 / 100.0 / 15 | 82.7 / 100.0 / 15 |
| storm | 98.1 / 100.0 / 20 | 98.1 / 100.0 / 20 | 98.1 / 100.0 / 20 |

Flood tour average is **50.8 → 43.0 → 44.2**, alerts **10 → 4 → 4**: sensitivity is still lower than as found. HYDE-PARK changes **69.6 WARNING (flood) → 46.9 MODERATE (pressure-selected storm) → 49.2 MODERATE (water-selected flood)**. It now has four agreeing neighbours and mesh 1.2, previously one and mesh 1.0. REGENTS-CANAL's explanation changes **three agreeing neighbours → one of four → three agreeing neighbours** as humidity and then pressure cease selecting hazards. The final explanation correctly puts humidity and pressure in supporting clauses. No tour scenario becomes worse than round 1 on its aggregate alert count, but as-found flood detection was stronger.

Band ablation (S SAFE, M MODERATE, W WARNING, C CRITICAL), again all three stages:

| Scenario | Sub-score bands, as found → round 1 → round 2 | Full-system bands, as found → round 1 → round 2 |
|---|---|---|
| normal | S:20 → S:20 → S:20 | S:20 → S:20 → S:20 |
| flood | S:8, M:8, C:4 → S:8, M:8, C:4 → S:8, M:8, C:4 | S:8, M:2, W:6, C:4 → S:8, M:8, C:4 → S:8, M:8, C:4 |
| heatwave | M:8, W:4, C:8 → M:8, W:4, C:8 → M:8, W:4, C:8 | M:8, W:1, C:11 → M:8, W:1, C:11 → M:8, W:1, C:11 |
| smog | M:8, C:12 → M:8, C:12 → M:8, C:12 | M:5, W:3, C:12 → M:5, W:3, C:12 → M:5, W:3, C:12 |
| storm | W:15, C:5 → W:15, C:5 → W:15, C:5 | W:1, C:19 → W:1, C:19 → W:1, C:19 |

### Storage, figures and validation

All replay JSON is sorted, compact (`separators=(",", ":")`, no indentation), UTF-8 with LF and a final newline. Held-out weeks, round-1 snapshots and every as-found copy use deterministic `.json.gz`: gzip mtime 0, no embedded filename. Plain event JSON remains available. Dashboard, figure, report, replay-fixture and reproduction readers accept plain or gzip JSON. The full CSV also uses deterministic gzip so the complete evidence fits the size limit. The baseline source snapshot is local and compressed. No observations were discarded to meet the budget.

The comparison figure uses **London-wide episodes as bar height**, with alert-hours as secondary labels: all three stages for events/2023, as found versus final for 2024. All other replay figures were regenerated from final outputs. The flood hero shows gauge-vs-grid rain, risk and corroboration; the map retains all gauges and actual returned grid centres with approximate footprints, no invented rainfall interpolation. Heat/storm figures show the peak node and other-node envelope. All figures use 200 dpi, an A4-width layout, attribution footers and the colour-blind-safe palette.

The final evidence directory is **8,054,696 bytes (8.055 MB decimal; 7.682 MiB)** by `du -sb evidence`, below the **12,000,000-byte** limit. All 53 stored JSON artifacts were checked for compact sorted formatting, LF and deterministic gzip headers. The replay bytes match across both hash seeds, all 32 preserved-baseline manifest entries match, the pre-2024 source hashes remain unchanged, and the complete CSV reconciles to every summary. Artifact generation succeeding does not mean the residual calibration concern passed.

### Remaining limitations

The three original quiet-event regressions pass, but the broader zero-below-WARNING target remains unmet on both development and test weeks. There is no independent meteorological truth set for these alerts, no measured precision/recall on recorded weeks and no forecast-skill claim. Episode counting does not turn a false warning into a correct one and can increase when runs fragment or labels change. Cold/smog warnings persist with moderate driving values and even without AI amplification.

A 30-day single-location archive baseline cannot cover all future or spatial weather/air combinations; environment replication is not independent spatial training. Five-percent training contamination does not bound future firing. Shared grid cells make mesh agreement dependent evidence. EU-AQI conversion and cold severity remain unvalidated. Water is an **estimated rain-to-water proxy**, not measured river depth. Only two gauges satisfy all-Good/3 km substitution; nearest wins without blending. The UTC gauge request omits the first BST hour and includes an hour outside the replay window; empty buckets represent gaps, not measured dryness, and coverage/outside totals remain explicit. Gridded rainfall smooths convective extremes; wind scoring uses sustained wind, not gusts. Numerical byte equality is verified in the recorded dependency environment, not promised across library upgrades.

### Round-2 commands and output tails

All final project commands in [commands.json](../evidence/replay/round-2/checks/commands.json) exited **0**. The suite is **360 tests**, up from round 1's 345 (the earlier as-found report recorded 313). One exploratory full-suite run exposed a stale flood-tour pin after the score changed to 44.2; the pin and README were updated from the real tour output, and the final full suite and judge suite both passed. No scoring change followed the test-year results. Initial commands also exposed missing dependencies; the environment was installed with the project's requirements and the preserved numerical versions before the recorded successful runs.

The new fixtures were fetched with the following loop, then all eleven fixtures passed the final all-fixture check:

```bash
for event in holdout-2024-03-04 holdout-2024-06-03 holdout-2024-09-02 holdout-2024-12-02; do
  python scripts/fetch_history.py --event "$event" || exit 1
done
python scripts/fetch_history.py --check
```

The first round-2 run scored flood grid/gauges, heat, Eunice and the four 2023 weeks, followed by the four 2024 weeks after freezing the scoring/feature hashes. These complete runs then verified all twelve final outputs twice:

```bash
PYTHONHASHSEED=1 python scripts/replay_event.py --all --out out/replay-seed-1
PYTHONHASHSEED=987654 python scripts/replay_event.py --all --out out/replay-seed-987654
python scripts/reproduce_as_found.py --out out/as-found-check
python scripts/calibration_report.py
python scripts/replay_figures.py
python scripts/evaluate.py
python scripts/demo_tour.py
python -m pytest -q
.venv/bin/ruff check --select F,E9 .
python scripts/judge_validate.py
git diff --check
du -sb evidence
```

The report command regenerates ablation and feature diagnostics as well as summary JSON and CSV. All four regenerated artifacts were additionally checked byte-identical on repetition. Temporary seed comparison directories were removed after verification; complete command outputs remain under `evidence/replay/round-2/checks/`. The preserved round-1 outputs and command logs are under `round-1/`.

Selected actual final tails:

`fetch-all.txt`:

```text
flood-2021-07-12: unchanged
heat-2022-07-19: unchanged
storm-2022-02-18: unchanged
holdout-2023-03-06: unchanged
holdout-2023-06-05: unchanged
holdout-2023-09-04: unchanged
holdout-2023-12-04: unchanged
holdout-2024-03-04: unchanged
holdout-2024-06-03: unchanged
holdout-2024-09-02: unchanged
holdout-2024-12-02: unchanged
```

`determinism.txt`:

```text
PASS: 12 replay outputs byte-identical in both runs (PYTHONHASHSEED=1 and 987654) and final evidence; scoring/feature hashes still match the pre-2024 lock.
```

`as-found-final.txt`:

```text
PASS: 12 original-code replays reproduce the preserved JSONs byte for byte
```

`pytest.txt`:

```text
........................................................................ [ 80%]
........................................................................ [100%]
```

`ruff.txt`:

```text
All checks passed!
```

`judge.txt`:

```text
  Climate Mesh — Judge Validation
================================================================
  Step                           Result   Detail
----------------------------------------------------------------
  1. Smoke test                  PASS     10/10 checks
  2. Pytest suite                PASS     360 passed
  3. Demo cycle (normal)         PASS     nodes=20 avg_risk=3.9 alerts=0
  4. Demo cycle (flood)          PASS     nodes=20 avg_risk=44.2 alerts=4
  5. Evidence export             PASS     5 files
----------------------------------------------------------------
  RESULT: PASS  (5/5 steps passed)
================================================================
```

`evaluate.txt`:

```text
       1.00            100.0%          100.0%          100.0%

  Intensity at which each configuration first reaches 90 % detection
  --------------------------------------------------------------
  sub-scores              0.80
  + AI                    0.80
  + AI + mesh             1.00
============================================================================
```

`demo-tour.txt`:

```text
  Sample explanation (flood, Regent's Canal (Little Venice)):
    Flood risk rising near Regent's Canal (Little Venice). Same trend seen across 3 nearby nodes. Risk score 100/100. Main contributors: critical water level (4.8 m). Supporting factor: very high humidity (99%). Supporting factor: falling pressure (996 hPa).

  RESULT: PASS (5/5 scenarios, deterministic, offline)
```

`figures.txt`:

```text
Wrote evidence/replay/figures/heat-2022-07-19.png
Wrote evidence/replay/figures/storm-2022-02-18.png
Wrote evidence/replay/figures/flood-2021-07-12-all-gauges.png
Wrote evidence/replay/figures/flood-2021-07-12-hero.png
Wrote evidence/replay/figures/flood-2021-07-12-gauge-map.png
Wrote evidence/replay/figures/calibration-before-after.png
```
