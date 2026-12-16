"""The outdoor sensor check: hour matching, metrics, conversions and privacy.

No network is used. The two reference fixtures are recorded downloads:

* ``fixtures/field_check/metar_sample.csv``: Iowa Environmental Mesonet
  ASOS/METAR archive, station EGLC, 2026-12-11 23:00 to 2026-12-14 01:00 UTC,
  retrieved 2026-12-15 from https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py
  with the same parameters ``scripts/field_check.py`` sends.
* ``fixtures/field_check/open_meteo_sample.json``: Open-Meteo historical
  forecast for the public demo node CENTRAL-LDN rounded to (51.51, -0.13),
  2026-12-11 to 2026-12-14, retrieved 2026-12-15. Weather data by
  Open-Meteo.com (CC BY 4.0).

The sensor side is synthetic: no field data exists yet. It is built here from
the modelled values plus known offsets, so the expected numbers are exact.
"""

from __future__ import annotations

import csv
import json
import math
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from scripts import field_check as fc

UTC = timezone.utc
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "field_check"
METAR = FIXTURES / "metar_sample.csv"
MODEL = FIXTURES / "open_meteo_sample.json"
ROOT = Path(__file__).resolve().parent.parent
# The public demo node, standing in for a private site in these tests.
SITE = {"latitude": 51.5070, "longitude": -0.1280}


def at(text: str) -> datetime:
    return datetime.fromisoformat(text)


def utc_hour(day: int, hour: int) -> datetime:
    return datetime(2026, 12, day, hour, tzinfo=UTC)


# --- Hour matching -----------------------------------------------------------

def test_each_moment_belongs_to_the_hour_centred_on_it():
    assert fc.hour_of(at("2026-12-12T09:30:00+00:00")) == utc_hour(12, 10)
    assert fc.hour_of(at("2026-12-12T10:29:59.900+00:00")) == utc_hour(12, 10)
    assert fc.hour_of(at("2026-12-12T10:30:00+00:00")) == utc_hour(12, 11)
    assert fc.hour_of(at("2026-12-12T09:29:59+00:00")) == utc_hour(12, 9)
    # A UK summer-time stamp is converted to UTC first.
    assert fc.hour_of(at("2026-07-01T10:10:00+01:00")) == datetime(2026, 7, 1, 9, tzinfo=UTC)


def readings_over(minutes: int, start: str = "2026-12-12T09:30:00+00:00", **values):
    """Two readings a minute for ``minutes`` minutes from ``start``."""
    base = at(start)
    row = {"temperature": 5.0, "humidity": 80.0, "pressure": 1012.0, "wind": 2.0, **values}
    for minute in range(minutes):
        for second in (0, 30):
            yield {"time": base + timedelta(minutes=minute, seconds=second), **row}


def test_a_sensor_hour_needs_readings_in_45_of_its_60_minutes():
    hours, _ = fc.sensor_hourly(readings_over(44))
    assert hours == {}
    hours, counts = fc.sensor_hourly(readings_over(45))
    assert list(hours) == [utc_hour(12, 10)]
    assert hours[utc_hour(12, 10)] == {
        "temperature": 5.0, "humidity": 80.0, "pressure": 1012.0, "wind": 2.0}
    assert counts["readings"] == 90


def test_the_sensor_hour_is_the_mean_and_implausible_values_are_dropped():
    rows = list(readings_over(60))
    for i, row in enumerate(rows):
        row["temperature"] = 4.0 if i % 2 else 6.0
        row["humidity"] = 150.0          # impossible: every value is rejected
    hours, counts = fc.sensor_hourly(rows)
    hour = hours[utc_hour(12, 10)]
    assert hour["temperature"] == pytest.approx(5.0)
    assert "humidity" not in hour
    assert counts["rejected"]["humidity"] == 120
    assert counts["rejected"]["temperature"] == 0


def test_station_reports_are_averaged_within_the_centred_hour():
    reports = [
        {"time": at("2026-12-12T09:50:00+00:00"), "temperature": 4.0, "humidity": None,
         "pressure": 1010.5, "wind": 3.0},
        {"time": at("2026-12-12T10:20:00+00:00"), "temperature": 6.0, "humidity": 90.0,
         "pressure": 1011.5, "wind": 5.0},
        {"time": at("2026-12-12T10:30:00+00:00"), "temperature": 9.0, "humidity": 70.0,
         "pressure": 1012.5, "wind": 1.0},
    ]
    hours = fc.station_hourly(reports)
    assert hours[utc_hour(12, 10)] == {
        "temperature": 5.0, "humidity": 90.0, "pressure": 1011.0, "wind": 4.0}
    assert hours[utc_hour(12, 11)]["temperature"] == 9.0


def test_only_hours_both_sides_have_are_compared():
    sensor = {utc_hour(12, 1): {"temperature": 5.0},
              utc_hour(12, 2): {"temperature": 6.0},
              utc_hour(12, 3): {"humidity": 80.0}}
    reference = {utc_hour(12, 2): {"temperature": 5.5},
                 utc_hour(12, 3): {"temperature": 1.0},
                 utc_hour(12, 4): {"temperature": 9.0}}
    result = fc.compare(sensor, reference, "temperature")
    assert result["n"] == 1
    assert result["bias"] == pytest.approx(0.5)


# --- Metrics -----------------------------------------------------------------

def test_metrics_match_a_hand_calculation():
    result = fc.metrics([(1.0, 0.0), (2.0, 2.0), (3.0, 2.0), (4.0, 6.0)])
    assert result["n"] == 4
    assert result["bias"] == pytest.approx(0.0)
    assert result["mae"] == pytest.approx(1.0)
    assert result["rmse"] == pytest.approx(math.sqrt(1.5))
    # Covariance 9, variances 5 and 19 (sums of squares about the means).
    assert result["r"] == pytest.approx(9 / math.sqrt(5 * 19))
    assert result["sensor_mean"] == pytest.approx(2.5)
    assert result["reference_mean"] == pytest.approx(2.5)


def test_metrics_stay_honest_when_there_is_nothing_to_correlate():
    assert fc.metrics([])["n"] == 0
    assert fc.metrics([])["bias"] is None
    flat = fc.metrics([(5.0, 1.0), (5.0, 2.0), (5.0, 3.0)])
    assert flat["r"] is None            # a stuck sensor has no correlation
    assert flat["bias"] == pytest.approx(3.0)


# --- Unit conversions ----------------------------------------------------------

def test_unit_conversions():
    assert fc.f_to_c(53.6) == pytest.approx(12.0)
    assert fc.f_to_c(32.0) == pytest.approx(0.0)
    assert fc.knots_to_ms(10) == pytest.approx(5.1444, abs=1e-4)
    assert fc.relative_humidity(12.0, 12.0) == pytest.approx(100.0)
    # IEM's own figure for a 12/09 METAR is 81.87 %.
    assert fc.relative_humidity(12.0, 9.0) == pytest.approx(81.89, abs=0.05)
    assert fc.sea_level_pressure(1000.0, 0.0) == pytest.approx(1000.0)
    assert fc.sea_level_pressure(1000.0, 100.0) == pytest.approx(1011.94, abs=0.05)


def test_metar_pressure_is_centred_because_qnh_is_rounded_down():
    assert fc.qnh_from_metar("EGLC 100020Z AUTO 24008KT 9999 SCT014 12/09 Q1020") == 1020.5
    assert fc.qnh_from_metar("EGLL 100050Z AUTO 24006KT 9999 NCD 11/10 Q0998 NOSIG") == 998.5
    assert fc.qnh_from_metar("KDSM 100054Z 18005KT 10SM CLR M02/M08 A3012") is None
    assert fc.qnh_from_metar("") is None


# --- Recorded reference data ---------------------------------------------------

def test_the_recorded_metar_download_parses():
    reports = fc.parse_metar_csv(METAR.read_text(encoding="utf-8"))
    assert len(reports) == 100
    first = reports[0]          # EGLC 112320Z AUTO 20005KT 9999 NCD 02/M01 Q1023
    assert first["time"] == datetime(2026, 12, 11, 23, 20, tzinfo=UTC)
    assert first["temperature"] == pytest.approx(2.0)
    assert first["humidity"] == pytest.approx(fc.relative_humidity(2.0, -1.0))
    assert first["pressure"] == 1023.5
    assert first["wind"] == pytest.approx(fc.knots_to_ms(5))


def test_a_failed_metar_download_gives_no_reports():
    assert fc.parse_metar_csv("Unknown station provided: XXXX\n") == []


def test_the_recorded_open_meteo_download_parses():
    payload = json.loads(MODEL.read_text(encoding="utf-8"))
    hours = fc.parse_open_meteo(payload)
    assert len(hours) == 96
    assert hours[utc_hour(12, 0)] == {
        "temperature": 1.6, "humidity": 80, "pressure": 1023.1, "wind": 1.4}
    payload["hourly_units"]["wind_speed_10m"] = "km/h"
    payload["hourly"]["wind_speed_10m"][24] = 3.6
    assert fc.parse_open_meteo(payload)[utc_hour(12, 0)]["wind"] == pytest.approx(1.0)


def test_the_nearest_station_and_its_distance_in_whole_km():
    assert fc.nearest_station(SITE["latitude"], SITE["longitude"]) == ("EGLC", 13)
    assert fc.nearest_station(51.47, -0.45)[0] == "EGLL"


# --- Verdicts --------------------------------------------------------------------

def result(n=48, bias=0.0, rmse=0.5, r=0.9):
    return {"n": n, "bias": bias, "mae": abs(bias), "rmse": rmse, "r": r,
            "sensor_mean": 5.0, "reference_mean": 5.0}


@pytest.mark.parametrize("measured,modelled,label", [
    (result(), result(), "PASS"),
    (result(), result(bias=3.0, rmse=3.0), "PASS"),
    (result(bias=3.0, rmse=3.0), result(), "CHECK"),
    (result(bias=3.0, rmse=3.0), result(bias=3.0, rmse=3.0), "FAIL"),
    (result(bias=3.0, rmse=3.0), result(n=5), "FAIL"),
    (result(n=5), result(), "CHECK"),
    (result(n=5), result(bias=3.0, rmse=3.0), "CHECK"),
    (result(n=5), result(n=0), "NO DATA"),
])
def test_only_measured_data_can_pass_or_fail_a_channel(measured, modelled, label):
    verdict, sentence = fc.verdict("temperature", measured, modelled, 13)
    assert verdict == label
    assert sentence


def test_temperature_targets_are_bias_and_rmse():
    assert fc.meets("temperature", result(bias=1.0, rmse=1.5)) is True
    assert fc.meets("temperature", result(bias=-1.1, rmse=1.2)) is False
    assert fc.meets("temperature", result(bias=0.2, rmse=1.6)) is False
    assert fc.meets("temperature", result(n=23)) is None


def test_wind_is_judged_on_pattern_not_size():
    # A sheltered sensor 1.5 m up reads far less than a 10 m airport mast.
    assert fc.meets("wind", result(bias=-3.0, rmse=3.5, r=0.75)) is True
    assert fc.meets("wind", result(bias=0.0, rmse=0.1, r=0.4)) is False
    assert fc.meets("wind", result(r=None)) is False


# --- Whole analysis on the recorded fixtures --------------------------------------

OFFSETS = {"temperature": 0.4, "humidity": -2.0, "pressure": 0.3}


def write_synthetic_sensor(path: Path, *, pressure_height_m: float | None = None) -> None:
    """One reading a minute, constant through each centred hour, at known offsets
    from the modelled value for that hour (wind at 0.4 of it)."""
    model = fc.parse_open_meteo(json.loads(MODEL.read_text(encoding="utf-8")))
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(fc.CSV_FIELDS)
        hour = utc_hour(12, 0)
        while hour <= utc_hour(13, 23):
            values = model[hour]
            pressure = values["pressure"] + OFFSETS["pressure"]
            if pressure_height_m is not None:      # what an uncalibrated sensor reads
                pressure /= fc.sea_level_pressure(1.0, pressure_height_m)
            for minute in range(60):
                stamp = hour - timedelta(minutes=30) + timedelta(minutes=minute, seconds=7)
                writer.writerow([stamp.isoformat(), values["temperature"] + OFFSETS["temperature"],
                                 values["humidity"] + OFFSETS["humidity"], pressure,
                                 values["wind"] * 0.4])
            hour += timedelta(hours=1)


@pytest.fixture
def analysed(tmp_path):
    readings = tmp_path / "readings.csv"
    write_synthetic_sensor(readings)
    out = tmp_path / "report"
    outcome = fc.analyse(readings_csv=readings, site=SITE, metar_file=METAR,
                         model_file=MODEL, out_dir=out, folder=tmp_path / "private")
    return outcome, out


def test_the_analysis_recovers_the_known_offsets(analysed):
    outcome, out = analysed
    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    channels = report["channels"]
    for channel, offset in OFFSETS.items():
        modelled = channels[channel]["modelled"]
        assert modelled["n"] == 48
        assert modelled["bias"] == pytest.approx(offset, abs=1e-6)
        assert modelled["rmse"] == pytest.approx(abs(offset), abs=1e-6)
        assert modelled["r"] == pytest.approx(1.0)
    assert channels["wind"]["modelled"]["sensor_mean"] == pytest.approx(
        0.4 * channels["wind"]["modelled"]["reference_mean"], rel=1e-4)
    # The station reports cover every sensor hour of the fixture.
    assert all(channels[c]["measured"]["n"] == 48 for c in fc.CHANNELS)
    assert report["references"]["measured"]["distance_km"] == 13
    assert {c["verdict"] for c in channels.values()} <= {"PASS", "CHECK", "FAIL"}
    assert (out / "figure.png").stat().st_size > 10_000
    assert outcome["report"]["channels"].keys() == set(fc.CHANNELS)


def test_station_pressure_is_reduced_to_sea_level_with_the_height(tmp_path):
    readings = tmp_path / "readings.csv"
    write_synthetic_sensor(readings, pressure_height_m=100.0)
    site = dict(SITE, height_m=100.0)
    outcome = fc.analyse(readings_csv=readings, site=site, pressure="station",
                         metar_file=METAR, model_file=MODEL, out_dir=tmp_path / "out",
                         folder=tmp_path / "private")
    modelled = outcome["report"]["channels"]["pressure"]["modelled"]
    assert modelled["bias"] == pytest.approx(OFFSETS["pressure"], abs=1e-6)


def test_without_a_height_station_pressure_uses_the_model_ground_plus_1_5_m(tmp_path):
    readings = tmp_path / "readings.csv"
    # The recorded Open-Meteo answer puts the ground at 29 m.
    write_synthetic_sensor(readings, pressure_height_m=29.0 + 1.5)
    outcome = fc.analyse(readings_csv=readings, site=SITE, pressure="station",
                         metar_file=METAR, model_file=MODEL, out_dir=tmp_path / "out",
                         folder=tmp_path / "private")
    report = outcome["report"]
    assert report["channels"]["pressure"]["modelled"]["bias"] == pytest.approx(
        OFFSETS["pressure"], abs=1e-6)
    assert "ground height plus 1.5 m" in report["sensor"]["pressure"]


NUMBER = re.compile(r"-?\d+\.\d+")
PLACE_WORDS = ["EGLC", "London City", "London", "Heathrow", "City Airport"]


def coordinate_tokens(text: str, value: float, decimals: int) -> list[str]:
    """Whole numbers in text equal to the coordinate written to ``decimals`` places
    (whole, so a pressure of 1020.128 is not a longitude of -0.128)."""
    return [token for token in NUMBER.findall(text)
            if len(token.split(".")[1]) == decimals
            and token.lstrip("-") == f"{abs(value):.{decimals}f}"]


def test_the_report_and_figure_contain_no_coordinates_or_place_names(analysed):
    outcome, out = analysed
    texts = {
        "report.md": (out / "report.md").read_text(encoding="utf-8"),
        "report.json": (out / "report.json").read_text(encoding="utf-8"),
        "figure text": "\n".join(outcome["figure_text"]),
        "figure file": (out / "figure.png").read_bytes().decode("latin-1"),
    }
    # The site, and the grid point Open-Meteo answered with, which is just as private.
    places = [(SITE["latitude"], SITE["longitude"]), (51.51147, -0.13078308)]
    for name, text in texts.items():
        for latitude, longitude in places:
            for decimals in range(3, 9):
                assert not coordinate_tokens(text, latitude, decimals), (name, decimals)
                assert not coordinate_tokens(text, longitude, decimals), (name, decimals)
            assert not coordinate_tokens(text, latitude, 2), name      # 51.51 never appears
            assert f"{int(latitude)}\N{DEGREE SIGN}" not in text, name
        for word in PLACE_WORDS:
            assert word not in text, (name, word)
    # The one location fact allowed: the distance, in whole kilometres.
    assert "13 km" in texts["report.md"]
    assert set(out.iterdir()) == {out / "report.md", out / "report.json", out / "figure.png"}


def test_a_report_that_would_leak_the_location_is_never_written(tmp_path, monkeypatch):
    readings = tmp_path / "readings.csv"
    write_synthetic_sensor(readings)
    real = fc.report_markdown
    monkeypatch.setattr(fc, "report_markdown",
                        lambda report: real(report) + "\nSite 51.5070, -0.1280\n")
    out = tmp_path / "report"
    with pytest.raises(fc.LocationLeak):
        fc.analyse(readings_csv=readings, site=SITE, metar_file=METAR,
                   model_file=MODEL, out_dir=out, folder=tmp_path / "private")
    assert not out.exists() or not any(out.iterdir())


def test_the_privacy_check_finds_a_planted_location():
    leaks = fc.location_leaks("bias 0.40; site 51.507, -0.128", SITE, "EGLC")
    assert leaks
    assert fc.location_leaks("measured station about 13 km away; bias +0.40", SITE, "EGLC") == []
    assert fc.location_leaks("compared with EGLC", SITE, "EGLC")


def test_the_cli_keeps_the_site_in_the_private_folder(tmp_path):
    readings = tmp_path / "readings.csv"
    write_synthetic_sensor(readings)
    private = tmp_path / "private"
    code = fc.main(["--folder", str(private), "analyse", "--lat", "51.5070", "--lon", "-0.1280",
                    "--readings", str(readings), "--metar-file", str(METAR),
                    "--model-file", str(MODEL), "--out", str(tmp_path / "out")])
    assert code == 0
    saved = json.loads((private / "site.json").read_text(encoding="utf-8"))
    assert saved == {"latitude": 51.507, "longitude": -0.128}
    assert (tmp_path / "out" / "report.md").exists()


def test_the_private_folder_is_git_ignored_but_the_fixtures_are_not():
    lines = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    rules = [line.strip() for line in lines if line.strip() and not line.startswith("#")]
    assert "/field_check/" in rules
    assert fc.FOLDER == ROOT / "field_check"
    # Anchored, so tests/fixtures/field_check/ is still committed.
    assert all(rule.startswith("/") for rule in rules if "field_check" in rule)
    import subprocess
    try:
        check = subprocess.run(["git", "check-ignore", "field_check/site.json",
                                "tests/fixtures/field_check/metar_sample.csv"],
                               cwd=ROOT, capture_output=True, text=True)
    except OSError:
        return                                   # no git here, e.g. a zip download
    if check.returncode in (0, 1):               # 128: not a usable git work tree
        assert check.stdout.split() == ["field_check/site.json"]


# --- Logging on the Pi -------------------------------------------------------------

def hardware_reading(stamp: str, source: str = "hardware") -> dict:
    from config.nodes import NODES_BY_ID
    from sensors.base import make_reading
    return make_reading(NODES_BY_ID["CENTRAL-LDN"], temperature=5.0, humidity=80.0,
                        air_quality=50.0, water_level=0.3, wind_speed=2.0, wind_chill=3.0,
                        heat_index=5.0, barometric_pressure=1012.0, source=source,
                        quality_flag="estimated", timestamp=stamp)


def test_harvest_copies_each_new_hardware_reading_once(tmp_path, monkeypatch):
    from data.database import init_db, insert_readings
    engine_db = tmp_path / "engine.db"
    monkeypatch.setenv("CLIMATE_MESH_DB", str(engine_db))
    init_db()
    insert_readings([hardware_reading("2026-12-12T10:00:00.100000+00:00"),
                     hardware_reading("2026-12-12T10:00:00.200000+00:00", "simulation"),
                     hardware_reading("2026-12-12T10:00:02.100000+00:00")])
    log = tmp_path / "readings.csv"
    assert fc.harvest(engine_db, log) == 2
    assert fc.harvest(engine_db, log) == 0
    insert_readings([hardware_reading("2026-12-12T10:00:04.100000+00:00")])
    assert fc.harvest(engine_db, log) == 1
    rows = list(csv.reader(log.open(encoding="utf-8")))
    assert rows[0] == list(fc.CSV_FIELDS)
    assert [r[0] for r in rows[1:]] == ["2026-12-12T10:00:00.100000+00:00",
                                        "2026-12-12T10:00:02.100000+00:00",
                                        "2026-12-12T10:00:04.100000+00:00"]
    assert rows[1][1:] == ["5.0", "80.0", "1012.0", "2.0"]


def test_a_line_cut_off_by_a_power_cut_is_dropped_before_resuming(tmp_path):
    log = tmp_path / "readings.csv"
    log.write_bytes(b"timestamp_utc,temperature_c,relative_humidity_pct,pressure_hpa,wind_speed_ms\n"
                    b"2026-12-12T10:00:00+00:00,5.0,80.0,1012.0,2.0\n"
                    b"2026-12-12T10:00:02+00:00,5.1,8")
    assert fc.last_logged_timestamp(log) == "2026-12-12T10:00:00+00:00"
    assert log.read_bytes().endswith(b"2.0\n")


STAND_IN_ENGINE = """
import signal, sys, time
sys.path.insert(0, {root!r})
signal.signal(signal.SIGTERM, lambda *_: signal.raise_signal(signal.SIGINT))
from config.nodes import NODES_BY_ID
from data.database import init_db, insert_readings
from sensors.base import make_reading
init_db()
try:
    while True:
        insert_readings([make_reading(
            NODES_BY_ID["CENTRAL-LDN"], temperature=5.0, humidity=80.0, air_quality=50.0,
            water_level=0.3, wind_speed=2.0, wind_chill=3.0, heat_index=5.0,
            barometric_pressure=1012.0, source="hardware", quality_flag="estimated")])
        time.sleep(0.05)
except KeyboardInterrupt:
    pass
"""


@pytest.fixture
def stand_in_engine(tmp_path):
    """A fake engine that writes hardware rows, so no sensor or model is needed."""
    script = tmp_path / "engine.py"
    script.write_text(STAND_IN_ENGINE.format(root=str(ROOT)), encoding="utf-8")
    return [sys.executable, str(script)]


pytestmark_posix = pytest.mark.skipif(sys.platform == "win32", reason="log mode runs on the Pi")


@pytestmark_posix
def test_a_log_runs_to_its_end_then_refuses_to_start_again(tmp_path, stand_in_engine):
    folder = tmp_path / "field_check"
    assert fc.run_log(days=3 / 86400, folder=folder, engine_argv=stand_in_engine,
                      poll_seconds=0.2) == 0
    state = json.loads((folder / "state.json").read_text(encoding="utf-8"))
    assert state["finished"] is True
    assert "pid" not in state
    hours, counts = fc.sensor_hourly(fc.read_sensor_csv(folder / "readings.csv"))
    assert counts["readings"] > 3
    assert fc.run_log(days=1, folder=folder, engine_argv=stand_in_engine,
                      poll_seconds=0.2) == 1


@pytestmark_posix
def test_a_stopped_log_resumes_to_its_original_end(tmp_path, stand_in_engine):
    folder = tmp_path / "field_check"

    def stop_once_something_is_kept(seconds):
        time.sleep(seconds)
        if fc.last_logged_timestamp(folder / "readings.csv"):
            raise KeyboardInterrupt      # what Ctrl-C or `field_check.py stop` delivers

    assert fc.run_log(days=6 / 86400, folder=folder, engine_argv=stand_in_engine,
                      poll_seconds=0.2, sleep=stop_once_something_is_kept) == 0
    paused = json.loads((folder / "state.json").read_text(encoding="utf-8"))
    assert "finished" not in paused and "pid" not in paused
    kept = fc.last_logged_timestamp(folder / "readings.csv")
    assert kept is not None

    assert fc.run_log(days=30, folder=folder, engine_argv=stand_in_engine,
                      poll_seconds=0.2) == 0
    finished = json.loads((folder / "state.json").read_text(encoding="utf-8"))
    assert finished["started_utc"] == paused["started_utc"]
    assert finished["ends_utc"] == paused["ends_utc"]
    assert finished["finished"] is True
    stamps = [row[0] for row in csv.reader((folder / "readings.csv").open(encoding="utf-8"))][1:]
    assert stamps == sorted(set(stamps))       # appended in order, never twice
    assert fc.last_logged_timestamp(folder / "readings.csv") > kept
