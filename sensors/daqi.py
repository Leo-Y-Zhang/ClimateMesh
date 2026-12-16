"""UK Daily Air Quality Index (DAQI) from pollutant concentrations.

Climate Mesh's canonical ``air_quality`` channel carries this index: an
integer from 1 to 10 in Defra's four bands (Low 1-3, Moderate 4-6, High 7-9,
Very High 10). One official scale runs from the adapters through the risk
engine to the words on screen.

Sources, checked on 15 December 2026:

* Breakpoints and averaging periods (one tab per pollutant):
  https://uk-air.defra.gov.uk/air-pollution/daqi?view=more-info
* Rounding, data capture and retrospective (daily) rules: Defra (2013),
  "Update on Implementation of the Daily Air Quality Index",
  https://uk-air.defra.gov.uk/assets/documents/reports/cat14/1304251155_Update_on_Implementation_of_the_DAQI_April_2013_Final.pdf
* Health advice for each band:
  https://www.gov.uk/government/publications/health-effects-of-air-pollution/health-advice-for-the-daily-air-quality-index-daqi

What this is, and is not. Defra defines the index on measured concentrations
(EU reference-equivalent for particles) with a 15-minute sulphur dioxide mean.
Climate Mesh applies the same breakpoints and averaging periods to modelled
hourly concentrations (CAMS, via Open-Meteo) and uses the hourly sulphur
dioxide mean as the best available stand-in for the 15-minute mean. Its value
is therefore an estimate made with Defra's rules, not an official Defra
reading, and every such reading stays ``quality_flag="estimated"``.
"""
from __future__ import annotations

import math

POLLUTANTS = ("nitrogen_dioxide", "ozone", "pm10", "pm2_5", "sulphur_dioxide")

# Inclusive upper bound, in whole ug/m3, of indices 1 to 9. Anything above the
# index-9 bound is index 10 ("or more" on the Defra tables).
UPPER_BOUNDS = {
    "ozone":            (33, 66, 100, 120, 140, 160, 187, 213, 240),
    "nitrogen_dioxide": (67, 134, 200, 267, 334, 400, 467, 534, 600),
    "sulphur_dioxide":  (88, 177, 266, 354, 443, 532, 710, 887, 1064),
    "pm2_5":            (11, 23, 35, 41, 47, 53, 58, 64, 70),
    "pm10":             (16, 33, 50, 58, 66, 75, 83, 91, 100),
}

# Defra's averaging period per pollutant, in hours. Ozone: running 8-hour
# mean. NO2: hourly mean. SO2: 15-minute mean on Defra's table; hourly here,
# the shortest period the hourly data can give. PM2.5 and PM10: 24-hour mean
# (the latest 24-hour running mean for the current day).
AVERAGING_HOURS = {"ozone": 8, "nitrogen_dioxide": 1, "sulphur_dioxide": 1,
                   "pm2_5": 24, "pm10": 24}

# Hours before the first scored hour that complete its longest (24-hour) mean.
LEAD_IN_HOURS = max(AVERAGING_HOURS.values()) - 1

# At least 75 % data capture for any mean (Defra 2013): 6 of 8 hours, 18 of 24.
def minimum_valid(hours: int) -> int:
    return math.ceil(0.75 * hours)


BANDS = {1: "Low", 2: "Low", 3: "Low", 4: "Moderate", 5: "Moderate", 6: "Moderate",
         7: "High", 8: "High", 9: "High", 10: "Very High"}

# Used only where no concentration exists at all (the hardware node has no
# air sensor; an archive or live hour can lack data). A typical Low value, so
# a gap never raises or suppresses an alert; such readings are never "ok".
PLACEHOLDER_INDEX = 2

HEALTH_ADVICE_URL = ("https://www.gov.uk/government/publications/health-effects-of-air-pollution/"
                     "health-advice-for-the-daily-air-quality-index-daqi")
_HIGH_ADVICE = {
    "general": "Try to reduce your exposure to air pollution, especially if you’re "
               "experiencing symptoms.",
    "at_risk": "Adults and children with lung or heart conditions, and older people: you "
               "should adapt physically demanding activities outdoors, especially if your "
               "symptoms get worse.",
}
# Quoted from the government page above; it gives one text for high and very high.
HEALTH_ADVICE = {
    "Low": {
        "general": "For most people, short term exposure to low levels of air pollution is "
                   "not an issue. Continue your usual outdoor activities.",
        "at_risk": "Some people might experience symptoms due to air pollution, even when "
                   "levels are low. Adults and children with lung or heart conditions are at "
                   "greater risk of experiencing symptoms.",
    },
    "Moderate": {
        "general": "For most people, short term exposure to moderate levels of air pollution "
                   "is not an issue. Continue your usual outdoor activities. However, if you "
                   "are experiencing symptoms, try to reduce your exposure to air pollution.",
        "at_risk": "Adults and children with lung or heart conditions: try to adapt physically "
                   "demanding activities outdoors, especially if your symptoms get worse.",
    },
    "High": _HIGH_ADVICE,
    "Very High": _HIGH_ADVICE,
}


def round_half_up(value: float) -> int:
    """Round to the nearest integer, halves upwards, exactly once (Defra 2013)."""
    return int(math.floor(float(value) + 0.5))


def _finite(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def pollutant_index(pollutant: str, concentration) -> int | None:
    """Index 1-10 for one averaged concentration, or None when there is none."""
    number = _finite(concentration)
    if number is None:
        return None
    whole = round_half_up(number)
    for index, upper in enumerate(UPPER_BOUNDS[pollutant], start=1):
        if whole <= upper:
            return index
    return 10


def clamp_index(value) -> int:
    """A canonical reading's value as a whole index between 1 and 10."""
    return min(10, max(1, round_half_up(value)))


def band(index) -> str:
    return BANDS[clamp_index(index)]


def index_text(index) -> str:
    whole = clamp_index(index)
    return f"air quality index {whole} of 10 ({BANDS[whole]})"


def window_mean(values) -> float | None:
    """Mean of one averaging window, or None below 75 % data capture.

    Means use unrounded inputs; rounding happens once, in pollutant_index.
    """
    valid = [v for v in (_finite(x) for x in values) if v is not None]
    if len(valid) < minimum_valid(len(values)):
        return None
    return sum(valid) / len(valid)


def running_means(values, hours: int) -> list[float | None]:
    """Trailing ``hours``-hour mean ending at each position (None if incomplete).

    A window that would reach before the first value is incomplete by
    definition, so it counts its missing hours against the 75 % rule.
    """
    out = []
    for end in range(len(values)):
        window = list(values[max(0, end - hours + 1):end + 1])
        window = [None] * (hours - len(window)) + window
        out.append(window_mean(window))
    return out


def _pollutant_series(hourly: dict) -> dict[str, list[int | None]]:
    series = {}
    for pollutant in POLLUTANTS:
        values = hourly.get(pollutant)
        if values is None:
            continue
        means = running_means(values, AVERAGING_HOURS[pollutant])
        series[pollutant] = [pollutant_index(pollutant, m) for m in means]
    return series


def index_series(hourly: dict) -> list[int | None]:
    """The current-hour index at every position of an hourly series.

    ``hourly`` maps pollutant names (Open-Meteo's names) to equal-length lists
    of hourly concentrations in ug/m3. Each hour's index is the highest of
    the pollutant indices available then; None when no pollutant has one.
    """
    series = _pollutant_series(hourly)
    length = max((len(v) for v in series.values()), default=0)
    out = []
    for i in range(length):
        available = [s[i] for s in series.values() if s[i] is not None]
        out.append(max(available) if available else None)
    return out


def hourly_detail(hourly: dict, position: int) -> dict[str, int | None]:
    """Each pollutant's own index at one position (for explanations and tests)."""
    return {p: s[position] for p, s in _pollutant_series(hourly).items()}


def daily_index(day: dict, previous: dict | None = None) -> dict:
    """Retrospective index for one measured day (Defra 2013, retrospective rules).

    ``day`` holds the day's 24 hourly means per pollutant; ``previous`` the
    hours just before it, so 8-hour ozone means ending early in the day are
    complete. PM2.5 and PM10 use the day's mean (at least 18 hours). NO2 and
    SO2 use the day's highest hourly mean; ozone the day's highest running
    8-hour mean. Running PM means are not used: Defra warns they overstate a
    day's index in retrospective analysis.
    """
    previous = previous or {}
    indices = {}
    for pollutant in POLLUTANTS:
        values = day.get(pollutant)
        if values is None:
            continue
        if pollutant in ("pm2_5", "pm10"):
            indices[pollutant] = pollutant_index(pollutant, window_mean(values))
            continue
        lead = list(previous.get(pollutant, []))
        hours = AVERAGING_HOURS[pollutant]
        means = running_means(lead + list(values), hours)[len(lead):]
        found = [pollutant_index(pollutant, m) for m in means if m is not None]
        indices[pollutant] = max(found) if found else None
    valid = [i for i in indices.values() if i is not None]
    overall = max(valid) if valid else None
    return {"pollutants": indices, "index": overall,
            "band": BANDS[overall] if overall is not None else None}
