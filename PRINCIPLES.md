# Principles
Checked: 2026-12-24

## Product principles
- Every reading, map point, alert and export says where it came from (hardware, live API, demo, simulation or archive)
  and how good it is (ok, estimated, stale or missing).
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
| A silent sensor goes on looking live | Its last value is marked stale after 15 seconds and dropped after 60; the street screen then says that it has no data | `tests/test_leaf_adapter.py::test_live_then_stale_then_fallback_as_the_leaf_goes_quiet`, `tests/test_street.py::test_a_silent_sensor_is_never_shown_as_a_level` |
| A sensor dies during a flood: after 60 seconds its place is scored on simulated or model values and can turn SAFE | Nothing on the map page but a "missing" mark; no alert says that the sensor is lost | OPEN: raise a "sensor silent" alert, and never step down from WARNING because of silence |
| The water comes within 3 cm of the sensor: the depth is dropped as `too_close` and the place falls from WARNING to SAFE | Nothing; the hub uses the rain alone when there is no depth | OPEN: read `too_close` after a rising depth as the highest level, and test it |
| A sensor that was knocked, or a Vernier channel without a number, reads as calm | Impossible depths are refused, but a distance far beyond the dry baseline is served as 0 cm with health ok, and a NaN is scored 0 as a hardware reading | OPEN: report such a reading as missing in `leaf_adapter.py` and `vernier_adapter.py` |
| Someone on the Wi-Fi sends a false "dry" | A replayed answer is refused; an invented one with a new start-up number is believed | OPEN: sign the answers with a key shared by the leaf and the hub |
| One sensor against all others: broken, or the only one that sees a real flood | A quarter off the score and the words "check the sensor", but still an alert at the site's own flood depth | `tests/test_corroboration.py::test_an_uncorroborated_reading_alerts_as_a_sensor_check_not_the_hazard`, `tests/test_leaf_adapter.py::test_the_only_leaf_to_see_a_flood_still_raises_an_alert` |
| The engine stops and the screens keep showing an old, calm picture | The street screen shows no level without fresh data; the dashboard warns after two minutes | `tests/test_street.py::test_street_apptest_smoke`, `tests/test_actionability.py::test_stale_readings_are_flagged_rather_than_shown_as_current` |
| Simulated values, or rules tuned after seeing the results, pass for evidence | The source label follows the real read; the scoring files are compared with the checksums of the lock | `tests/test_source_honesty.py::test_failed_hardware_read_never_labels_hardware`, `tests/test_round3_lock.py::test_every_locked_file_is_unchanged` |
