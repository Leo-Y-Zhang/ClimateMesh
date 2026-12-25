# Live demo: one real leaf node in the mesh (3 minutes)

The story for a judging panel: a real Pico 2 W leaf measures water in a tub on the
table, and the mesh decides what that water means. On its own it is treated as
a possible sensor fault; when its neighbours agree, it becomes a corroborated
flood with an action plan; when it dries, it is safe again.

Every claim in the script below is what the engine really does with these
settings. `tests/test_leaf_demo.py` runs the same three steps through the real
risk engine and fails if any of them stops being true.

## Before the judges arrive (about 10 minutes)

1. Fix the leaf on a stand above a clear plastic tub on the table, sensor
   pointing down, about 30 cm above the bottom of the tub. Power it from the
   phone charger. Set its dry baseline to the empty tub
   ([leaf_node.md, step 7](leaf_node.md#7-calibrate)).
2. In `data/sensor_config.json`, `leaf_node`: the leaf's `address`,
   `"node_id": "REGENTS-CANAL"` and `"flood_depth_cm": 5` (on the bench, 5 cm of
   water in the tub stands for this site flooding).
3. Clear old alerts: `python scripts/reset_demo_db.py`. (After an alert fires,
   another of the same type for the same node is held back for 15 minutes, so
   reset before every rehearsal and before the real thing.)
4. Start the engine and the dashboard in two terminals:
   ```bash
   python run.py --mode leaf-bench --judge-mode
   python -m streamlit run dashboard/app.py
   ```
   `leaf-bench` keeps the leaf real and makes every other node the digital twin,
   which follows the scenario buttons; `--judge-mode` holds the twin steady.
5. Check `python scripts/leaf_check.py` ends with `RESULT: LEAF NODE LIVE`.
6. On the dashboard: scenario **Normal**, the **Live Map** tab open. Have a jug
   with enough water for 6 to 7 cm in your tub, and a towel.

Changes appear within about 7 to 10 seconds: the engine reads every 2 seconds,
believes a new depth when the next reading agrees, scores every 3 seconds, and the dashboard refreshes every 2 seconds.

## The script

**0:00 to 0:30. Introduce the leaf.** "This Pico 2 W is a real sensor: it measures
the distance down to the water and counts rain, and it stands in for Regent's
Canal. The other 19 nodes are our digital twin." Point at the node's
**Physical Sensor** badge, then at **Digital Twin (Demo)** on the others. On
the **Hardware Readiness** tab, show "Leaf node live", its last reading a few
seconds ago and its depth, 0.0 cm.

**0:30 to 1:15. Step 1: water under the lone leaf.** Pour water into the tub to
6 or 7 cm, clearly past the 5 cm flood depth. Regent's Canal turns **WARNING**
(about 66 out of 100 at 6 cm, 71 at 7 cm), and the **Act now** panel reads:

> Check the sensor at Regent's Canal (Little Venice): it reports critical water
> level (5.3 m), but none of its 4 neighbours within 6 km sees the same thing.
> Treat as a possible sensor fault and verify before acting.

Its playbook is the sensor check: look at the node, compare it with its
neighbours. Say: "One sensor alone cannot cry wolf. No neighbour agrees, so the
mesh damps it by a quarter and asks a person to check the sensor." If asked
about the "5.3 m": the leaf's depth is put on the engine's water-level scale for
this site, where the flood depth reads 4.5 m, the point at which the water
score turns critical. It is not the depth in the tub.

**1:15 to 2:15. Step 2: the neighbours flood.** Click **Flood** in the sidebar.
Only the digital twin changes; the leaf and its water stay real. Regent's Canal
becomes **CRITICAL 100/100**: "Flood risk rising near Regent's Canal (Little
Venice). Same trend seen across 3 nearby nodes." The alert is now a **flood**
alert with the flood playbook: check and clear drains, look for standing water
on low paths and at the doors, check the way out is clear. Say: "The same
water, but now three of its four neighbours see the same trend, so the mesh
escalates it instead of doubting it."

**2:15 to 2:50. Step 3: dry it.** Slide the tub out from under the sensor (or
empty it). Regent's Canal drops to **SAFE 0/100**, even though the neighbours are
still in the flood scenario: "The leaf's own measurement drives its node. No
water there, no alarm there." Then click **Normal**: everything is SAFE.

**2:50 to 3:00. Close on honesty.** "Every reading says where it came from. If I
unplug the dry leaf, within 15 seconds its node is marked stale, and after a minute
it goes back to the digital twin, marked missing, and an alert says 'check the
sensor'. If I unplug it while the water is up, the last level stays, marked stale:
silence is never read as safe."

## What happens exactly

With the settings above (dry depth 0.5 cm, flood depth 5 cm), as computed by the
engine; `tests/test_leaf_demo.py` checks every row with the same settings:

| Water in the tub | Neighbours | Water score on its own | Regent's Canal | Why |
|---|---|---|---|---|
| 0 cm | Normal | SAFE (0) | SAFE 0 | nothing raised |
| 4 cm | Normal | WARNING (69) | MODERATE 52 | rising but unconfirmed: the "Check the sensor" text appears, no alert yet |
| 6 cm | Normal | CRITICAL (88) | WARNING 66, sensor-check alert | no neighbour agrees: damped ×0.75 |
| 7 cm | Normal | CRITICAL (95) | WARNING 71, sensor-check alert | as above |
| 6 cm | Flood | CRITICAL (88) | CRITICAL 100, flood alert | 3 of 4 neighbours agree: ×1.2 |
| 0 cm | Flood | SAFE (0) | SAFE 0 | the leaf is dry; the neighbours' flood does not change it |

So pour clearly past the flood depth: just below it, the node stays MODERATE and
no alert fires.

The engine's bounded escalation (since round 3) lets supporting factors, the AI
and the mesh lift a node at most one band above the band its driving hazard
reaches on its own. It never comes into play in this demo: at 6 cm the water
score alone is already CRITICAL, so the corroborated CRITICAL is within the
rule, and the lone reading is damped, not raised. The test checks that no row
is capped.

## If something goes wrong

- **The leaf does not answer at the venue.** Put the Pi and the leaf on a phone
  hotspot (set the hotspot's name and password in the Pico's `config.py`
  beforehand) and update `address`. Venue and school guest Wi-Fi often stop
  devices talking to each other.
- **No alert appears in step 1.** An alert of that type fired less than 15
  minutes ago (run `python scripts/reset_demo_db.py`), or the water is below the
  flood depth.
- **Nothing works.** `python run.py --mode demo --scenario flood --judge-mode`
  still shows the whole mesh, honestly labelled as the digital twin.
