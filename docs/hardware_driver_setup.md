# Climate Mesh — Vernier Hardware Driver Setup

This is the exact, reproducible setup for the **one physical node** (a Vernier
**Go Direct Weather** sensor, model **GDX-WTHR**, over USB). Climate Mesh is
**sensor-ready, not sensor-dependent** — the full pipeline runs without any of
this. Follow it only when you actually connect a sensor.

> **Honesty note:** installing these libraries does *not* make the dashboard
> claim hardware data. A node emits `source="hardware"` **only** after
> `VernierAdapter` opens a real device and reads it. Verify with
> `python scripts/test_hardware_read.py`, which prints **REAL HARDWARE** or
> **FALLBACK SIMULATION**.

## Which package and which module (the part that confuses people)

There are **two different things** with similar names, and you need both:

| Thing | What it is | How you get it |
|-------|-----------|----------------|
| **`godirect`** | The low-level Vernier Go Direct driver. A real PyPI package. | `pip install godirect` |
| **`gdx`** | Vernier's high-level helper *module* (`gdx.py`) that wraps `godirect`. **Not on PyPI.** | Copied from Vernier's `godirect-examples` repo |

The adapter (`sensors/vernier_adapter.py`) imports the **helper**:

```python
from gdx import gdx as gdx_module
```

So you need a `gdx/` package folder (containing `gdx.py`) importable on the
Python path — i.e. placed in the project root — **and** the `godirect` package
it depends on installed via pip. Installing only `godirect` is not enough; the
`from gdx import gdx` import will fail until the `gdx/` helper is present.

## Tested Raspberry Pi 5 install

On the Pi, from the repository root:

```bash
./setup_pi.sh --hardware
```

Tested on a Raspberry Pi 5 (2 GB) running Raspberry Pi OS Lite 64-bit (Debian 13
"trixie", Python 3.13) with a GDX-WTHR on USB. Besides the normal environment it:

1. installs `godirect` into the virtual environment;
2. fetches the `gdx` helper from Vernier's `godirect-examples` repository at a
   pinned commit and copies it to `./gdx` (skipped if `./gdx/gdx.py` exists);
3. writes `/etc/udev/rules.d/99-vernier.rules`, which gives the `plugdev` group
   access to Vernier USB devices (vendor `08f7`), and adds you to `plugdev` if
   needed. Over SSH, or from a boot service, there is no desktop session to
   grant USB access, so without this rule the device does not open;
4. runs `python scripts/test_hardware_read.py`.

Preview every step with `./setup_pi.sh --hardware --dry-run`.

The planned MQ-7 air-quality channel is not read by the adapter yet; when it
is wired, it also needs `pip install adafruit-blinka adafruit-circuitpython-ads1x15`
and the I2C bus (`sudo raspi-config nonint do_i2c 0`).

After this, `from gdx import gdx` resolves to `./gdx/gdx.py`, and
`sensors/hardware_status.py` will report the driver library as available. The
`gdx/` folder is intentionally git-ignored (it is a vendored third-party helper,
re-fetched per machine).

## Connect and verify

```bash
# Plug the GDX-WTHR into a USB port and power it on, then:
python scripts/test_hardware_read.py     # prints REAL HARDWARE vs FALLBACK SIMULATION
python run.py --mode hardware            # one physical node over a simulated mesh
```

In the dashboard's **Hardware Readiness** tab the node provenance badge flips to
**Physical Sensor** once a device is actually read.

## "Sensor not detected" troubleshooting

Work through these in order:

1. **`ModuleNotFoundError: No module named 'gdx'`**
   The `gdx/` helper is missing. Re-run step 2 above and confirm `./gdx/gdx.py`
   exists. Run the command from the **project root** so `gdx` is importable.

2. **`No module named 'godirect'`**
   Run `pip install godirect` inside the **same** virtual environment you launch
   `run.py` from (`which python` should point at `.venv/bin/python`).

3. **Driver imports, but no device opens (stays FALLBACK SIMULATION)**
   - Check the USB cable and that the sensor's LED is on (charged/powered).
   - `lsusb` should list the Vernier device.
   - Try a different USB port / cable; some cables are charge-only.
   - Check `/etc/udev/rules.d/99-vernier.rules` exists and you are in `plugdev`
     (`id -nG`); `./setup_pi.sh --hardware` sets up both. Unplug and replug the
     sensor after adding the rule.
   - The adapter retries a failed open three times, and reopens a device that
     stops answering mid-run, so a brief USB hiccup does not need a restart.

4. **`Bluetooth`/`GoDirect` errors**
   This setup uses **USB** (`device.open(connection="usb")`). Bluetooth is not
   required; ignore BLE backend warnings.

5. **Air-quality channel (MQ-7 + ADS1115) not found**
   - The adapter does not read the MQ-7 yet (it is planned; see
     `docs/hardware_integration_plan.md`), so air quality is always an
     `estimated` placeholder on the hardware node, wired or not. These checks
     only confirm the wiring is ready for when it does.
   - Enable I2C (`sudo raspi-config nonint do_i2c 0`) and reboot.
   - `i2cdetect -y 1` should show the ADS1115 (commonly `0x48`).
   - The weather sensor works **without** any of this.

6. **It still falls back — and that is fine.**
   A missing or unreadable sensor is a *supported, honest* state. The pipeline
   keeps running on clearly-labelled simulated data; nothing is ever presented
   as a physical reading that was not measured.

## What the hardware node measures (and what it does not)

The GDX-WTHR senses **temperature, humidity, barometric pressure, wind speed**
(and derived wind chill / heat index). It does **not** sense **air quality** or
**water level** — those two channels remain conservative placeholders, which is
exactly why a genuine hardware reading is flagged `quality_flag="estimated"`
rather than `"ok"`. See `docs/hardware_integration_plan.md` for the optional
MQ-7 air-quality and future water-quality channels.

## Reconciliation summary (so all docs agree)

- **`requirements.txt`** lists `godirect`, `adafruit-blinka`,
  `adafruit-circuitpython-ads1x15` as commented, optional extras.
- **`sensors/vernier_adapter.py`** imports `from gdx import gdx` (the helper).
- **This document** is the single source of truth for getting both pieces in
  place. README and the dashboard Hardware Readiness tab link here.

## Start at boot with no screen

On a Pi with no desktop (Raspberry Pi OS Lite, reached over SSH), run
`./setup_pi.sh --hardware --service`. It installs the engine (`--mode auto`:
the sensor if one opens, else live weather, else simulation), the dashboard
(port 8501) and the street display (port 8502) as systemd user services, and
enables linger so they start at boot with nobody logged in. All three listen on
127.0.0.1 only; view them from a laptop with
`ssh -L 8501:127.0.0.1:8501 -L 8502:127.0.0.1:8502 <user>@<pi>`. Check them
with `systemctl --user status 'climate-mesh-*'`; if the sensor was plugged in
after boot, `systemctl --user restart climate-mesh-engine`. Remove with
`./setup_pi.sh --service --uninstall`. `--service` and `--kiosk` are
alternatives.

## Street kiosk and on-device evidence

For the Pi's desktop window/wall display, run `./setup_pi.sh --kiosk` from the
repository root. It installs the normal environment, enables engine/street
systemd user services and adds marked Chromium autostart blocks for Bookworm's
labwc and Wayfire desktops. Preview with `--kiosk --dry-run`; remove it with
`--kiosk --uninstall`. Configure desktop autologin and screen blanking yourself
using the printed `sudo raspi-config nonint do_boot_behaviour B4` and
`sudo raspi-config nonint do_blanking 1` commands. No linger is required.

Run `python scripts/pi_day.py` inside the virtual environment to collect timed
local Markdown/JSON evidence, including the exact hardware diagnostic and a
60-second `auto` run's actual data sources. `--quick` skips the full suite and
live run explicitly. Reports hash the hostname and scrub usernames/home paths;
they never upload anything. See [Street display on the Pi](../README.md#street-display-on-the-pi)
and [On-device evidence](../README.md#on-device-evidence-pi_day) for screen sizes,
query options, report contents and optional screenshot generation.
