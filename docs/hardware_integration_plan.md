# Climate Mesh — Hardware Integration Plan

Climate Mesh is **sensor-ready, not sensor-dependent**. The full pipeline runs
today on simulated and live-API data; physical sensors are a clean drop-in for
the future. **No physical sensor feeds the mesh yet.** The first one, the
[Pico 2 W leaf node](leaf_node.md), had its first bench check on 28 December 2026.
This document is about the Vernier weather sensor: why adding it is straightforward
and exactly what we will do when it arrives.

## The canonical-reading contract (why it's a drop-in)

Every data source — simulated, live-API or physical — emits the **same canonical
reading shape**:

```text
node_id, node_name, environment, latitude, longitude,
temperature, humidity, air_quality, water_level, wind_speed,
wind_chill, heat_index, barometric_pressure,
source, is_simulated, quality_flag, scenario, timestamp
```

Because the risk engine, dashboard and evidence scripts only ever see this
shape, the source behind it is interchangeable. The `source`, `is_simulated` and
`quality_flag` fields keep us honest about where each number came from. Adapters
live in `sensors/`: `base.py` (the contract), `simulated_adapter.py`,
`api_adapter.py`, `vernier_adapter.py` and `hardware_status.py`.

## The Vernier USB pathway (already implemented)

The physical pathway is already written in `sensors/vernier_adapter.py` for the
**Vernier Go Direct Weather sensor (GDX-WTHR)** over USB. It reads temperature,
humidity, barometric pressure and wind, and maps them into the canonical fields.
Until a device is present, `hardware` mode runs this single physical node over a
**simulated mesh** and falls back gracefully if no sensor is detected.

### Optional air-quality channel
The canonical `air_quality` field is the UK Daily Air Quality Index, which is set by
five pollutants: ozone, nitrogen dioxide, sulphur dioxide, PM2.5 and PM10. The channel
therefore needs a sensor for at least one of those, for example a **PM2.5/PM10 particle
sensor**, and would give that pollutant's part of the index only. The part is not
chosen yet. (An earlier version of this plan named an MQ-7. It measures carbon monoxide,
which the index does not use, so it cannot feed this channel.) Nothing is written yet:
`vernier_adapter.py` reads no air-quality sensor, so until it does, air quality on
the hardware node stays a placeholder and the reading stays `quality_flag="estimated"`.

## Steps when the sensors arrive

1. Install the driver: `pip install godirect`.
2. Copy Vernier's `gdx/` helper folder into the project root, so that
   `from gdx import gdx` resolves (exact commands in
   [hardware_driver_setup.md](hardware_driver_setup.md)).
3. Connect the GDX-WTHR to the Raspberry Pi 5 over **USB**.
4. (Optional) Wire the air-quality sensor, once one is chosen and the adapter reads it.
5. Run:
   ```bash
   python run.py --mode hardware
   ```
6. Confirm the **Hardware Readiness** dashboard tab shows the device as detected
   and emitting canonical readings.

## Validation against the digital twin

The physical node is checked against its **digital twin** for the same
location. In `hardware` mode the physical reading takes that node's place in
the mesh, so a hardware run's evidence export holds only `source="hardware"`
rows for it (plus `quality_flag="missing"` simulation rows for any read that
failed); the twin's rows come from a second run. Export the hardware run
(`python scripts/export_evidence.py` → `evidence/readings.csv`), keep a copy,
then run `--mode api` (live Open-Meteo data for the same coordinates) over a
comparable period, export again, and compare the two for that `node_id`.
Close agreement validates the sensor; large divergence flags a fault or a real
environmental event worth investigating.

## The sensor-swap promise

**Any device that emits the standard canonical reading shape can join the mesh.**
We are not locked to one vendor: future **GDX-CO2** (carbon dioxide) and
**GDX-WQ** (water-quality) Vernier sensors are simply further channels — write a
small adapter that outputs the canonical fields, and the new node appears on the
map, scores through the same risk engine and exports through the same evidence
scripts. No changes to the core are required.
