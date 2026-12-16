# Rain-gap study: protocol (declared before the data)

Climate Mesh claims that street-scale rain gauges see intense rain that public
gridded weather data misses. Until now the evidence was one hour: on 12 July
2021 the Environment Agency (EA) gauge at Putney Heath measured 33.24 mm while
the Open-Meteo grid cell for the nearby node showed 1.5 mm. This protocol turns
that anecdote into a statistic fixed in advance. It was committed and pushed on
its own, before any of the data it scores were downloaded. The machine-readable
copy is [`evidence/rain-gap/protocol.json`](../evidence/rain-gap/protocol.json);
the analysis reads every threshold from that file, and the tests check that the
published summary was computed under it.

> Note added 16 December 2026, after the study; the protocol itself is unchanged.
> The 33.24 mm above came from the replay's misaligned quarter-hours. Under this
> protocol's hour rule Putney Heath's wettest hour is 31.29 mm, and replay round 3.1
> now uses the same rule ([replay report](replay_report.md#round-31-gauge-hour-alignment)).

Throughout, **measured gauge** means an EA rain gauge reading and **modelled
grid** means a weather-model value for a grid cell.

## Question

In clock hours when an EA tipping-bucket rain gauge in and around Greater London
measured intense rain, how much rain did the modelled grid show for the grid
cell containing that gauge? And, so the answer cannot be one-sided, how often
did the grid show heavy rain while the gauge stayed dry?

## What was looked at before declaring

API documentation; the EA rainfall station list (metadata only); EA 15-minute
and daily rainfall at three gauges for 2020, outside the study period, to settle
the timestamp convention; the repository's 12 July 2021 replay fixture, which
motivated the study, plus one Open-Meteo request for that day confirming the
model below; and Open-Meteo UKV temperature (not rain) for three days in 2022 to
confirm when that archive starts. No other rainfall value inside the period.

## Period

Hours ending 2021-01-01 01:00 UTC to 2026-01-01 00:00 UTC: five complete years,
1,826 days, 43,824 hours, all in UTC so clock changes never create or remove an
hour. Five summers of convective storms are included. The cost was checked
first: one EA request per gauge per year returns about 35,000 rows, under the
API's 100,000-row default, so the study needs 165 EA requests made one at a time.

## Gauges

- **Source:** the EA Hydrology API station list,
  `stations.json?observedProperty=rainfall&lat=51.5070&long=-0.1280&dist=40&_limit=500`.
  The `dist` unit is undocumented (it returned stations up to 63 km away), so it
  is only a pre-filter.
- **Rule:** every station with a 15-minute rainfall total measure
  (`...-rainfall-t-900-mm-qualified`) within **25.0 km** (great-circle,
  `config.nodes.haversine_km`) of the project's central London point
  (51.507 N, 0.128 W), open or closed. 25 km covers most of Greater London and
  reproduces, less Dartford at 25.4 km, the 34-gauge set the replay already uses.
- **Frozen list:** the rule gave **33 stations** on 16 December 2026, listed with
  their measure ids in `protocol.json`. That list is used even if the live list
  later changes; any difference is reported.

## Gauge hours

- **Data:** EA Hydrology API 15-minute rainfall totals (qualified series), Open
  Government Licence v3.0, one CSV request per gauge per calendar year, one
  request in flight at a time, with retries and a local cache.
- **Timestamps:** UTC, and each value is the total for the 15 minutes *ending*
  at its timestamp. Evidence (2020 data): every day had exactly 96 readings,
  clock-change days included, and on all 90 days where it matters the EA daily
  total (09:00 to 08:59) equals the values stamped 09:15 to 09:00, never those
  stamped 09:00 to 08:45.
- **Hour rule:** the hour ending at T is the sum of the values stamped T-45,
  T-30, T-15 and T minutes, rounded to 0.001 mm. That is exactly the hour
  Open-Meteo labels T.
- **Quality:** the primary sample uses hours whose four readings are all
  **Good** ("manually inspected and there are no obvious or known data issues").
  A sensitivity analysis uses every complete hour whatever its flag (Good,
  Estimated, Suspect, Unchecked).
- **Gaps:** an hour with fewer than four usable values (absent, Missing, no
  value, or a timestamp repeated with different values) is excluded and counted.
  A gap is never treated as a dry hour. The undocumented `completeness` field is
  counted but not used: in 2020 it marks every Putney Heath reading from August
  onwards as Incomplete, Good readings included.

Note on the existing replay: `simulation/replay.py` puts the readings stamped
HH:00 to HH:45 into the hour labelled HH:00, which is rain from (HH-1):45 to
HH:45, and compares it with a grid value covering (HH-1):00 to HH:00. This study
uses the conventions above instead; the replay itself is not changed here.

## Modelled grid

- **Primary: ECMWF IFS 9 km**, the model the replays use (for the replay's 12
  July 2021 fixture day, `models=ecmwf_ifs` returns exactly the default values).
  Open-Meteo archive API, `models=ecmwf_ifs`, `hourly=precipitation`,
  `timezone=GMT`, `cell_selection=nearest`, requested at each gauge's own
  coordinates; the returned cell centre identifies the cell containing the
  gauge, and gauges in the same cell must get identical series. Values are the
  documented preceding-hour sum, stored to 0.1 mm. CC BY 4.0, Open-Meteo.com.
- **Secondary: Met Office UKV 2 km** (`models=ukmo_uk_deterministic_2km`,
  Open-Meteo historical-forecast API, stitched from the first hours of
  successive runs), available from 1 March 2022. Reported separately on its own
  period, next to the IFS on exactly the same gauge-hours, and never pooled.

## Events and metrics

- **Unit:** the gauge-hour (one gauge, one clock hour). Event sets: gauge
  **>= 10 mm**, **>= 20 mm** and **>= 30 mm**. 30 mm in an hour was the one-hour
  threshold of the Extreme Rainfall Alert service the EA and the Met Office
  launched in 2008, later run by the Flood Forecasting Centre.
- **Per event hour:** gauge mm, grid mm, the largest grid value from T-1 h to
  T+1 h, ratio (grid / gauge) and difference (gauge - grid).
- **Per threshold:** gauge-hours, distinct clock hours, distinct event days (the
  UTC date each hour began) and gauges; the share with grid < 5.0 mm in the same
  hour; the share with grid < 5.0 mm in every hour from T-1 h to T+1 h; and
  distributions (n, mean, min, 10th, 25th, 50th, 75th, 90th percentile, max).
- **Headline (the single primary outcome):** among gauge-hours >= 20 mm in the
  primary sample, the share in which the IFS cell showed < 5.0 mm in the same
  hour, with a 95% percentile interval from 10,000 resamples of event days
  (seed 20261216), because hours in one storm are not independent.
- **Two-sided checks:** over every primary-sample gauge-hour, 2x2 tables at 10,
  20 and 30 mm (both, gauge only, grid only, neither; hit rate, frequency bias,
  false-alarm ratio); and the reverse check: when the grid showed >= 5, >= 10 or
  >= 20 mm, how often the gauge recorded 0 mm, < 1 mm, or < 5 mm.
- **Also reported:** a per-gauge table, and Putney Heath on 12 July 2021 placed
  within the distribution.

## Sensitivity analyses

1. Any documented quality flag instead of Good only.
2. Without 12 July 2021, the day that motivated the study.
3. Timing tolerance of one hour either side (above).
4. UKV 2 km on its own period (above).

## Commitments

Thresholds, gauges, alignment, quality rule, models and metrics are frozen here.
Every number is reported whatever it shows, including results that weaken the
project's claim. Any departure forced by the data or the services is listed
under Deviations in the report, with its reason. Not tested: radar products,
whether the model put the storm in a neighbouring cell, sub-hourly peaks, and
gauge errors beyond the EA flags.

Outputs: `evidence/rain-gap/` (derived hourly table, event-hour CSV, summary,
report, two figures, sha256 manifest), produced offline by
`python scripts/rain_gap.py`; `--fetch` downloads into the git-ignored
`out/rain-gap-cache/`.
