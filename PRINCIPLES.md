# Principles
Checked: 2026-12-28

## Product principles
- Every reading, map point, alert and export says where it came from (hardware, live API, demo, simulation or archive)
  and how good it is (ok, estimated, stale or missing).
- No data is never shown as calm. A place whose sensor went quiet, blind or wrong keeps its last high level or says that
  it has no reading, and somebody is told to check the sensor.
- One sensor on its own never raises the flood advice. It raises "check the sensor", so nobody is sent to a river on the
  word of a broken part, and a real flood that only one sensor sees is still reported.
- It runs with no internet, no sensors and no account, on a Raspberry Pi 5 or any computer.
- It is not an official warning system. It advises, it sends nothing to anyone (the text message is a preview), and it
  always points to the official warnings.
- No sensor has been proven in the field yet. Until one has, no result is called a field result.

## Design principles
- One reading shape for every source, so nothing after the adapter knows or cares where a number came from:
  `sensors/base.py`. "Simulated" is worked out from the source there and cannot be set by hand.
- The hub asks, the sensor answers. The hub opens no port to the network and refuses an answer with a missing, extra,
  impossible or contradictory field: `sensors/leaf_adapter.py`. The dashboard listens on this machine only:
  `.streamlit/config.toml`.
- Extras never make an emergency. Neighbours, the AI, humidity and pressure together lift a place at most one band above
  what its own hazard reaches: `escalation_ceiling` in `backend/risk_engine.py`.
- One function decides which advice a place gets, so the map, the alert and the detail page cannot disagree:
  `alert_type_for` in `backend/risk_engine.py`.
- The scoring was fixed before the 2025 test weeks were fetched, and its files are held by checksum:
  `evidence/replay/round-3-lock.json`. A repair to an open row below therefore belongs in the adapters or in `run.py`,
  or it needs a new, declared round.

## Threat model
Worth protecting: a person's trust that "SAFE" means somebody measured and it is safe. The enemy is mostly not a person but
a sensor that goes quiet or says "dry" in a flood; a person on the same Wi-Fi could do it on purpose. Left out on purpose:
theft or vandalism of the box, and break-ins to the Pi itself.

| What could go wrong | What stops it | Proof |
| :-- | :-- | :-- |
| A silent sensor goes on looking live | Its last value is marked stale after 15 seconds; after 60 it is dropped, or kept and still marked stale if water was up; the street screen says that it has no good reading | `tests/test_leaf_adapter.py::test_live_then_stale_then_fallback_as_the_leaf_goes_quiet`, `tests/test_street.py::test_a_silent_sensor_is_never_shown_as_a_level` |
| A sensor dies during a flood, a heatwave or a gale, and its place turns SAFE on simulated or model values | What it last measured is kept, marked stale, until it measures again; after 60 seconds an alert says "check the sensor" | `tests/test_never_calm_without_data.py::test_a_leaf_that_falls_silent_in_a_flood_keeps_its_level`, `tests/test_never_calm_without_data.py::test_a_station_lost_in_a_heatwave_or_a_gale_keeps_its_last_values` |
| The water comes within 3 cm of the sensor, too close to measure | After rising water `too_close` is the highest level until there is a depth again; on a dry sensor it is a leaf or an insect, so it raises only "check the sensor" | `tests/test_never_calm_without_data.py::test_rising_water_that_blinds_the_sensor_is_the_highest_level`, `tests/test_never_calm_without_data.py::test_too_close_on_a_dry_sensor_is_a_sensor_to_check_never_a_flood` |
| One stray echo decides: an insect crosses the beam and then sits on a dry sensor, or a single "dry" echo comes from under water | One reading alone changes nothing (only the first one after the hub starts counts at once): the middle one of the last three depths counts, and after a gap a level falls only on three depths in a row. A flood is seen one reading (2 seconds) later for it | `tests/test_never_calm_without_data.py::test_one_echo_above_a_dry_floor_decides_nothing`, `tests/test_never_calm_without_data.py::test_stray_dry_echoes_under_water_do_not_end_a_high_level` |
| A calm level that nobody measured stands on a map, in a counter, a table, a sentence or an export | Without a good reading "SAFE" is shown as "NO READING", and a higher level as, for example, "WARNING (old data)"; the scores and alerts in the export carry the quality flag of their reading | `tests/test_no_reading_on_screen.py::test_a_calm_score_without_a_reading_is_nowhere_called_safe`, `tests/test_no_reading_on_screen.py::test_the_export_keeps_the_quality_next_to_every_score_and_alert` |
| A sensor that was knocked, or a Vernier channel without a number, reads as calm | A distance well beyond the dry ground is no depth; a Vernier number that is absent or impossible makes the reading missing; `run.py` marks any other reading without a number as missing | `tests/test_never_calm_without_data.py::test_a_knocked_sensor_gives_no_depth`, `tests/test_never_calm_without_data.py::test_a_channel_without_a_number_is_missing_not_calm`, `tests/test_never_calm_without_data.py::test_a_reading_with_a_number_missing_is_stored_as_missing` |
| The leaf restarts in a storm, or its clock is on another day, and today's rain is lost | Rain already counted today stays counted; a wrong day or a stuck rain gauge raises "check the sensor" | `tests/test_never_calm_without_data.py::test_rain_counted_before_the_leaf_restarts_still_counts`, `tests/test_never_calm_without_data.py::test_a_clock_on_another_day_does_not_throw_the_rain_away` |
| The hub restarts while a sensor is silent, or while it answers `too_close` from under the water: what it last measured is forgotten, so its place can start again at SAFE | It is marked missing, and an alert says "check the sensor" after 60 seconds | OPEN: read the last level back from `data/leaf_status.json` |
| A sensor goes on measuring "dry" (frozen at one distance, with new numbers) while the water rises | Nothing; it looks like a good reading of a dry place | OPEN: compare it with the rain and the neighbours, and alert on a distance that never moves at all |
| A sensor is knocked by about 5 cm, less than a "moved" sensor needs: 5 cm of water reads as dry, 10 cm as MODERATE | Nothing between two visits | OPEN: measure the dry distance again at each visit (`scripts/leaf_depth_check.py`), and alert on a dry distance that jumps and stays |
| A sensor hears the water only every 16 seconds or more; each depth is dropped as a lone one, and nobody is told | Two depths up to a minute apart count when they agree to 3 cm and nothing sat on the sensor in between; a depth that does not count does not end the wait for "check the sensor" | `tests/test_never_calm_without_data.py::test_a_flood_measured_only_now_and_then_is_seen`, `tests/test_never_calm_without_data.py::test_depths_now_and_then_that_do_not_agree_are_a_sensor_to_check` |
| A sensor hears the water only now and then while it rises by more than 3 cm from one depth to the next, and then the water covers it | "Check the sensor" and NO READING; in simulation 19 of 20 such floods gave no flood warning | OPEN: believe rising depths too, without believing the stray echoes of an insect |
| A sensor that hears the water only every second time or less stays at its high level when the ground is dry again (the whole dry hour of a simulation) | The level is too high, never too low; if a minute passes without a depth that counts, an alert says "check the sensor" | OPEN: let the level fall on three depths that agree, even with answers without a depth in between |
| Water rises over the sensor within about 4 seconds: seen once at most, then blind | "Check the sensor" after a minute, no flood warning (5 of 20 simulated floods of 48.5 cm in 4 s) | OPEN: one deep echo and then nothing looks the same when an insect sits down; a second sensor higher up would tell |
| Something stays in the beam for two readings or more on a dry sensor (a twig, a bag, a slow insect) | It counts as water, but one sensor alone raises only "check the sensor" | OPEN: no single sensor can tell the two apart |
| A lost sensor repeats "check the sensor" every 15 minutes until it is repaired, 96 times a day, more often when the reason changes, and people stop reading it | Nothing | OPEN: say it once, then once a day |
| Rain is counted from midnight, so a place that is high from rain alone starts the new day calm | Nothing; it is the declared rule for every source, and a depth sensor does not depend on it | OPEN: needs a new, declared round (`sensors/api_adapter.py` is locked) |
| The live feed or the archive has no pollution figures for an hour: the air is scored as Low | The reading is marked estimated | OPEN: needs a new, declared round (`sensors/api_adapter.py` and `sensors/history_adapter.py` are locked) |
| At a site with fewer than two neighbours (only Ilford) one sensor alone does raise the flood advice | The text says that no neighbour can confirm it | OPEN: needs a new, declared round (`backend/risk_engine.py` is locked); until then put no leaf there |
| Someone on the Wi-Fi sends a false "dry" | A replayed answer is refused; an invented one with a new start-up number is believed | OPEN: sign the answers with a key shared by the leaf and the hub |
| The power fails while the leaf writes its diary, or comes and goes for weeks | A line is there whole or not at all, and at most the last five minutes are lost. Cut at every step of a write, under the real MicroPython on a simulated flash chip | `tests/micropython/power_cut.py`, `tests/micropython/ninety_days.py`, `tests/test_leaf_diary.py::test_nothing_is_written_behind_half_a_line` |
| After a power cut the leaf does not know the time, and its rain lands on the wrong day | The line has no time until a later line of the same start-up tells it; if none ever does, it stays without one and is not compared | `tests/test_leaf_collect.py::test_lines_from_before_the_clock_was_set_get_their_time`, `tests/test_leaf_compare.py::test_tips_nobody_can_place_are_counted_apart` |
| Someone on the Wi-Fi asks the leaf for `config.py`, which holds the Wi-Fi password, or tries to change something on it | The leaf understands two questions, `/reading` and `/log?from=` with a number. No text from the network becomes a file name, and nothing is written | `tests/test_leaf_loop.py::test_no_request_reaches_a_file`, `tests/test_leaf_loop.py::test_the_diary_is_asked_for_by_a_line_number_and_nothing_else` |
| Someone on the Wi-Fi reads the diary: the rain, the depth, and when the power was off | Nothing; whoever is on the Wi-Fi can read it | OPEN: the same shared key as for false answers (above) |
| A published rain comparison tells where the leaf stands: the official gauges and their numbers are public, so an exact total or a date finds the gauge | The published report holds no name, distance, date or official amount, and is refused if one gets in. Tried on the 33 London gauges of the rain-gap study: a median of 9 still fit a published report; an exact total would have left one alone in 6 of 10 cases | `tests/test_leaf_compare.py::test_the_public_report_holds_no_date_and_no_amount_of_the_official_gauge`, `tests/test_leaf_compare.py::test_a_report_that_names_the_gauge_is_refused`; OPEN: in 2 of 100 cases one gauge was still left alone |
| The leaf hangs while nobody is there | The chip's watchdog restarts it when the main loop has stood still for two minutes, or the chip for 8 seconds | `tests/micropython/watchdog.py`, `tests/test_leaf_loop.py::test_the_running_loop_keeps_the_watchdog_fed`; OPEN: never seen on a real Pico |
| Someone on the Wi-Fi asks or reads so slowly that the leaf measures nothing else until its watchdog restarts it | A client has 3 seconds to ask and 10 to take the whole answer; tips are counted meanwhile | `tests/test_leaf_loop.py::test_slow_clients_one_after_another_cost_no_line_and_no_tip` |
| One sensor against all others: broken, or the only one that sees a real flood | A quarter off the score and the words "check the sensor", but still an alert at the site's own flood depth | `tests/test_corroboration.py::test_an_uncorroborated_reading_alerts_as_a_sensor_check_not_the_hazard`, `tests/test_leaf_adapter.py::test_the_only_leaf_to_see_a_flood_still_raises_an_alert` |
| The engine stops and the screens keep showing an old, calm picture | The street screen shows no level without fresh data; the dashboard warns after two minutes | `tests/test_street.py::test_street_apptest_smoke`, `tests/test_actionability.py::test_stale_readings_are_flagged_rather_than_shown_as_current` |
| Simulated values, or rules tuned after seeing the results, pass for evidence | The source label follows the real read; the scoring files are compared with the checksums of the lock | `tests/test_source_honesty.py::test_failed_hardware_read_never_labels_hardware`, `tests/test_round3_lock.py::test_every_locked_file_is_unchanged` |
