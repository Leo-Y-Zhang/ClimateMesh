# Field check: is the physical sensor telling the truth?

One outdoor check of the Vernier GDX-WTHR on the Pi. For 3 to 7 days the Pi keeps
every reading; afterwards a script compares each hour with the nearest official
airport weather station (**measured**) and with Open-Meteo for the sensor's spot
(**modelled**), and judges each channel against targets fixed in advance.

## Before you start

- The Pi is set up with `./setup_pi.sh --hardware` and
  `python scripts/test_hardware_read.py` prints **REAL HARDWARE**.
- You have the sensor, a long USB cable, the Go Direct Weather Vane (WTHR-VANE),
  a tripod or pole, and a sunshade: a white plate or board fixed 20 to 30 cm above
  the sensor, open at the sides.
- The Pi stays on Wi-Fi during the check, or has its clock battery fitted: the
  comparison is hour by hour, so the clock must be right. `log` warns if it is not.
- **Set the sensor's height once.** In Vernier Graphical Analysis, open the
  Barometric Pressure meter, choose Calibrate, enter the sensor's height above sea
  level in metres (ground height from a map plus about 1.5 m), Keep, Apply. The
  sensor then reports sea-level pressure, as the station and the model do, and so
  does the rest of Climate Mesh. Can't do it? See *Pressure* below.

## 1. Place it

- Over grass or soil, ideally **more than 10 m from buildings**, walls, fences,
  tarmac, cars and vents (WMO siting class 3); never beside a wall, window, vent or
  bin store. Note the distances; a sketch with distances helps the write-up. No
  photos that show a house, street or person.
- **About 1.5 m above the ground** (WMO: 1.25 to 2 m), on the tripod with the vane
  so the sensor turns into the wind.
- **In shade, with air moving through.** Sunshine on the sensor is the biggest
  error for cheap stations; the sunshade stops it without blocking the wind.
- The sensor is water resistant, not waterproof: put a drip loop in the cable so
  rain runs off before the socket. **The Pi stays dry**: indoors, or in a closed
  box out of the rain.

## 2. Start

On the Pi, in the project folder:

```bash
source .venv/bin/activate
systemctl --user stop climate-mesh-engine   # only if you installed --service or --kiosk:
                                            # one program at a time can hold the sensor
python scripts/test_hardware_read.py        # must say REAL HARDWARE
mkdir -p field_check
nohup python scripts/field_check.py log --days 5 >> field_check/log.txt 2>&1 &
```

`nohup ... &` keeps it running after you close SSH. It runs the normal engine
(`run.py --mode hardware`) and copies every sensor reading (one every 2 seconds)
into `field_check/readings.csv`, because the engine's database keeps only 30
minutes. The dashboards show no fresh data meanwhile; to watch the live sensor,
start a display on the check's own database:
`CLIMATE_MESH_DB=field_check/engine.db python -m streamlit run dashboard/street.py --server.port 8503`.

## 3. Look after it

Once a day, run `python scripts/field_check.py status`. Readings kept should grow
by about 43,000 a day and the last one should be seconds old. Check the vane turns
and the impeller spins freely; clear leaves and webs.

## 4. Stop and resume

- It stops by itself at the end time.
- To stop early: `python scripts/field_check.py stop` (or Ctrl-C if it runs in
  the terminal). Nothing kept is lost.
- After a stop or a power cut, run the same `nohup ... log` line again: it
  resumes and keeps the original end time. Missing hours are left out of the
  comparison, never filled in.
- Afterwards: `systemctl --user start climate-mesh-engine` if you stopped it.

## 5. Analyse

On the Pi, or on any computer with the repository and internet (copy
`field_check/readings.csv` across first):

```bash
python scripts/field_check.py analyse --lat <latitude> --lon <longitude>
```

The location is saved to `field_check/site.json`, so later runs need only
`python scripts/field_check.py analyse`. The report, its data and a figure go to
`evidence/field-check/<first day>_<last day>/` (`report.md`, `report.json`,
`figure.png`). The archive of airport reports is sent only a station code and
dates; Open-Meteo is sent the location rounded to 0.01 degree (about 1 km) and
dates. `--offline` repeats an analysis from the last downloads.

**Pressure.** If the sensor's barometric calibration was left at 0 m (Station
Pressure and Barometric Pressure then read the same in Graphical Analysis), add
`--pressure station --height <metres above sea level>` and the script reduces it
to sea level with the sensor's own formula.

## What the numbers mean

Each channel is compared hour by hour with each reference.

| Number | Meaning |
|---|---|
| Hours | hours where both sides have data |
| Bias | average of sensor minus reference: positive means the sensor reads high |
| MAE | average size of the difference, ignoring its sign |
| RMSE | like MAE, but big misses count more |
| r | correlation: 1 when the two rise and fall together, 0 when unrelated |

**PASS**: meets the target against the measured station. **CHECK**: misses it
against the station but meets it against the model (the distance may be the
reason), or only the model could be compared. **FAIL**: misses against the
station and the model does not explain it. **NO DATA**: under 24 matched hours.
A model can raise a question but never pass or fail the sensor.

How hours are matched: times are UTC; hour H covers H-30 min to H+30 min. The
sensor's value is the mean of its readings, used only if they cover 45 of the 60
minutes (the 75 % rule in Directive 2008/50/EC, Annex VII); the station's is the
mean of its reports (usually two, at :50 and :20); the model's is its value at H.

## Targets, fixed before any field data

| Channel | Target | Why |
|---|---|---|
| Temperature | mean within 1.0 °C, RMSE at most 1.5 °C | a site more than 10 m from buildings (WMO class 3) can add up to 1 °C [1]; the station reports whole degrees [2]; the sensor claims 0.2 °C [5] |
| Relative humidity | mean within 5 %RH, RMSE at most 8 %RH | 1 °C of siting error is about 6 %RH in damp air; good amateur stations stay within 4 %RH of a reference [4]; the station's humidity, from whole-degree temperature and dew point, is uncertain by about 3 %RH [1, 2] |
| Pressure (sea level) | mean within 1.0 hPa, RMSE at most 1.5 hPa | the sensor claims 0.2 hPa [5] and sea-level pressure barely changes over a few km; QNH is rounded down to a whole hPa, so 0.5 hPa is added to centre it [2]; a height setting wrong by 8 m alone shifts it 1 hPa |
| Wind | correlation at least 0.6; speed not judged | wind measured near 2 m is WMO class 4 or 5, where siting changes the speed by over half or by an unknown amount [1], so only whether it follows windy and calm hours is judged; 0.6 is our own choice |

## Honest limits

- One sensor, one site, a few days: a check of the sensor and where it stands, not
  a calibration. Moving it means a new check.
- Neither reference is at the sensor. The station is an open airfield some km
  away (cities stay warmer at night); the model averages over a km or more.
- The GDX-WTHR has no radiation screen. Expect a warm bias in sunshine without
  the sunshade; poorly shielded amateur stations read over 1 °C warm by day [4].
- Vernier recommends 5 to 60 °C and 20 to 80 %RH; long spells outside that,
  especially very damp air, can offset the humidity reading for a while [5]. A UK
  winter is often outside it.
- Wind 1.5 m up among obstacles will read far below the airport's 10 m wind.
- Privacy: reports hold no coordinates, place names or station names, only the
  distance to the station in whole km, and the script refuses to write one that
  would. Share the report folder; keep `field_check/` (your location and raw
  readings) private.

## Sources

1. WMO, *Guide to Meteorological Instruments and Methods of Observation* (WMO-No. 8,
   2014 edition), Part I, Chapter 1, Annex 1.B, siting classifications (also
   ISO 19289); Chapter 4, Annex 4.B, humidity formulae.
2. Regulation (EU) 2017/373, Annex V, MET.TR.205 and MET.TR.210 (METAR: whole
   degrees, QNH rounded down, 10-minute mean wind):
   <https://www.legislation.gov.uk/eur/2017/373/annex/V/division/2>
3. Directive 2008/50/EC, Annex VII (an hourly value needs 45 minutes of data):
   <https://www.legislation.gov.uk/eudr/2008/50/annex/VII>
4. Bell, Cornford and Bastin (2015), How good are citizen weather stations?
   Addressing a biased opinion, *Weather* 70(3), 75-84, doi:10.1002/wea.2316.
5. Vernier, Go Direct Weather System user manual: <https://www.vernier.com/manuals/gdx-wthr/>
6. Iowa Environmental Mesonet ASOS/METAR download service:
   <https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py?help>. Open-Meteo
   Historical Forecast API: <https://open-meteo.com/en/docs/historical-forecast-api>
   (weather data by Open-Meteo.com, CC BY 4.0).
