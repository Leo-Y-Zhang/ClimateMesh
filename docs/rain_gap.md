# Rain-gap study: does the public grid miss intense local rain?

Climate Mesh's case for local rain gauges rested on one hour: on 12 July 2021 the
Environment Agency (EA) gauge at Putney Heath measured 33.24 mm while the Open-Meteo
grid cell for the nearby node showed 1.5 mm (the replay's figures then; with its
quarter-hours aligned, the gauge's hour is 31.29 mm, below). This study replaces that anecdote with a
five-year statistic whose rules were fixed and pushed before any of its data were
downloaded ([protocol](rain_gap_protocol.md), commit `cc23f7c`). The full generated
report, with every table, is [`evidence/rain-gap/report.md`](../evidence/rain-gap/report.md).

**Measured gauge** = an EA tipping-bucket gauge, four 15-minute readings summed into a
clock hour (UTC). **Modelled grid** = ECMWF IFS 9 km hourly precipitation for the grid
cell containing that gauge, the model the replays use. 33 gauges within 25 km of central
London, hours ending 1 January 2021 01:00 to 1 January 2026 00:00. Primary sample: hours
whose four readings are all flagged Good by the EA (1,029,485 gauge-hours).

## Result

When a gauge measured at least **20 mm** in a clock hour, the grid cell containing it
showed **less than 5 mm in 12 of 14 gauge-hours (85.7%)**. Those 14 hours fell on 8 days
at 11 gauges, so the 95% interval from resampling whole days is wide: **55.6% to 100%**.

| Measured gauge | Gauge-hours (days) | Grid < 5 mm, same hour | Grid also >= that threshold | Median grid | Median grid share of gauge |
|---|---:|---:|---:|---:|---:|
| >= 10 mm | 194 (69) | 170 (87.6%) | 0 | 1.0 mm | 7.5% |
| >= 20 mm | 14 (8) | 12 (85.7%) | 0 | 0.7 mm | 2.2% |
| >= 30 mm | 4 (3) | 4 (100%) | 0 | 0.6 mm | 1.7% |

The grid never reached 10 mm in an hour in which a gauge did. Over all 1,029,485
gauge-hours it showed 10 mm or more 23 times, against 194 for the gauges (frequency bias
0.12), and 20 mm or more in none of them. Both exceptions at 20 mm were on autumn days (5 and 20
October 2021) when the grid showed 6.8 mm; on the other six days it stayed below 5 mm.

![Measured gauge against modelled grid](../evidence/rain-gap/figures/gauge-vs-grid.png)

## The other direction

The disagreement is not one-sided, and it should not be presented as if it were. In the
660 gauge-hours where the grid showed at least 5 mm, the gauge measured under 5 mm in
81.5% of them, under 1 mm in 46.5% and nothing at all in 19.7%. In the 23 where the grid
showed at least 10 mm, the gauge measured under 5 mm every time. An hourly grid value
and a point gauge differ in both directions: the grid spreads rain over a cell of roughly
8 km by 11 km, and a gauge records only what falls into its funnel.

## Sensitivity checks (all declared in advance)

- **Any EA quality flag** (Good, Estimated, Suspect, Unchecked): 26 gauge-hours reach
  20 mm and the grid showed under 5 mm in 24 (92.3%; interval 76.5% to 100%). All 12
  hours of 30 mm or more had grid under 5 mm.
- **Without 12 July 2021**, the day that motivated the study: 10 of 12 (83.3%; 50% to 100%).
- **Timing:** allowing the grid an hour either side, the share at 10 mm falls from 87.6% to
  82.0%; at 20 mm it is unchanged.
- **A finer model, Met Office UKV 2 km** (available from March 2022, same gauge-hours):
  it does much better than the 9 km grid but still misses half. On the 6 gauge-hours of
  20 mm or more in that period it showed under 5 mm in 3 (50%), where the IFS showed under
  5 mm in all 6. At 10 mm it showed under 5 mm in 50.4% (IFS 96.6%) and reached 10 mm
  itself in 16 of 119. It produces heavy hours far more often than the 9 km grid
  (frequency bias 0.64 at 10 mm and 0.83 at 20 mm, against 0.19 and 0 for the IFS on the
  same hours), but none of its five hours of 20 mm or more matched a gauge hour of 20 mm,
  and in four of them the gauge measured under 5 mm.

## Putney Heath, in context

Under this protocol's hour alignment, Putney Heath's wettest hour on 12 July 2021 is
31.29 mm (16:00 to 17:00 BST). The 9 km cell that contains the gauge showed 1.0 mm that
hour and 2.0 mm the hour before. Its grid share, 3.2%, is typical rather than unusual:
57.1% of the 14 hours of 20 mm or more had a share at or below it. The original 33.24 mm
and 1.5 mm came from the replay, which uses the PUTNEY node's cell. It summed the readings
stamped 15:00 to 15:45 UTC, which cover rain from 14:45 to 15:45 UTC, and set them against
that cell's hour of 15:00 to 16:00 UTC (the replay fixtures' hour labels are UTC). Replay
round 3.1 now uses this study's hour rule ([replay report](replay_report.md#round-31-gauge-hour-alignment)):
its Putney Heath peak is the same 31.29 mm, against 1.5 mm in the PUTNEY node's cell that hour.

## What it means for a school

If a school relied on the public 9 km grid for its own site, it would almost never see
the intense hours a gauge on its roof would record: over five years around London, the
grid showed under 5 mm in about six of every seven gauge-hours of 20 mm or more, and
never 10 mm when a gauge did. Such hours are rare at any single point. Dividing the counts
above by the gauge-years observed gives one or two hours of 10 mm or more per gauge per
year, and one of 20 mm or more every six to eight years. That rarity is part of why an
area average misses them. A school gauge measures what the grid cannot. It does not
replace the grid, which also sees rain a single gauge misses.

## Caveats

- **Points and areas.** A gauge samples a funnel; a grid cell is an average over roughly
  8 km by 11 km. A grid value well below a local downpour is the expected result of averaging,
  not an error in the model. That averaging is exactly the gap a local gauge fills.
- **Small numbers at the top.** 14 hours at 20 mm and 4 at 30 mm, clustered on a few
  storm days. Hours in one storm are not independent; the interval resamples whole days,
  and one September 2024 storm crosses midnight UTC, so it counts as two days.
- **Gauge errors and gaps.** About a quarter of complete gauge-hours carry a non-Good
  flag, mostly Suspect, and some real extremes are among them; the conclusion holds with
  and without them. Hours with a missing reading are excluded, never counted as dry.
  Tipping buckets tend to under-record the most intense bursts and wind reduces catch,
  which would make measured extremes, if anything, too low.
- **Which grid.** The result is for ECMWF IFS 9 km, the model the replays use. UKV 2 km
  does better, as above. Radar rainfall (about 1 km) was not tested.
- **Region and period.** One metropolitan area and five years; other places and other
  years may differ.

## Reproduce

```bash
python scripts/rain_gap.py          # offline, from evidence/rain-gap/hourly.json.gz
python scripts/rain_gap.py --fetch  # re-download into the git-ignored out/rain-gap-cache/
python -m pytest tests/test_rain_gap.py
```

Contains Environment Agency data (Open Government Licence v3.0). Weather data by
Open-Meteo.com (CC BY 4.0).
