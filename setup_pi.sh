#!/bin/bash
# Climate Mesh - Raspberry Pi 5 setup script.
#
# This sets up the full pipeline so it runs WITHOUT any physical sensors.
# Hardware support (Vernier Go Direct) is optional: add --hardware.
#
# Run:  chmod +x setup_pi.sh && ./setup_pi.sh [--hardware] [--service | --kiosk]
#
#   --hardware   Vernier GDX-WTHR over USB: driver, gdx helper, USB permission
#   --service    start the engine and both dashboards at boot, no login needed
#                (Raspberry Pi OS Lite, reached over SSH)
#   --kiosk      the street display full screen on the Pi's own desktop
#   --uninstall  with --service or --kiosk: remove what that option installed
#   --dry-run    print what would happen and change nothing

set -euo pipefail

kiosk=false
service=false
hardware=false
uninstall=false
dry_run=false
for arg in "$@"; do
    case "$arg" in
        --kiosk) kiosk=true ;;
        --service) service=true ;;
        --hardware) hardware=true ;;
        --uninstall) uninstall=true ;;
        --dry-run) dry_run=true ;;
        *) echo "Unknown option: $arg" >&2; exit 2 ;;
    esac
done
if "$kiosk" && "$service"; then
    echo "--kiosk and --service are alternatives: choose one" >&2
    exit 2
fi
if "$uninstall" && ! "$kiosk" && ! "$service"; then
    echo "--uninstall requires --kiosk or --service" >&2
    exit 2
fi
repo_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
installer_args=()
if "$dry_run"; then installer_args+=(--dry-run); fi
if "$service"; then installer_args+=(--headless); fi
if "$uninstall"; then
    python3 "$repo_dir/scripts/pi_kiosk.py" --uninstall "${installer_args[@]}"
    exit
fi

# Vernier's gdx helper is not on PyPI; it is fetched from Vernier's examples
# repository at this commit, so every Pi gets the same file.
GDX_COMMIT=23fa491f3ca24fdf40bc6c3ffc4147ac90f087b0
GDX_URL="https://codeload.github.com/VernierST/godirect-examples/tar.gz/$GDX_COMMIT"
UDEV_RULE=/etc/udev/rules.d/99-vernier.rules
# Over SSH or from a boot service there is no desktop seat to grant USB access,
# so the sensor (USB vendor 08f7) is opened to the plugdev group.
UDEV_TEXT='SUBSYSTEM=="usb", ATTRS{idVendor}=="08f7", MODE="0660", GROUP="plugdev"'

run() {
    echo "RUN $*"
    if ! "$dry_run"; then "$@"; fi
}

hardware_setup() {
    echo "WRITE $UDEV_RULE ($UDEV_TEXT)"
    if ! "$dry_run"; then
        echo "$UDEV_TEXT" | sudo tee "$UDEV_RULE" >/dev/null
    fi
    run sudo udevadm control --reload-rules
    run sudo udevadm trigger --subsystem-match=usb --attr-match=idVendor=08f7
    me="$(id -un)"
    if ! id -nG "$me" | grep -qw plugdev; then
        run sudo usermod -aG plugdev "$me"
        echo "      Added $me to plugdev: log out and in (or reboot) before reading the sensor."
    fi
    run pip install godirect
    if [ -f gdx/gdx.py ]; then
        echo "      gdx helper already present in ./gdx"
    else
        echo "RUN fetch the gdx helper (godirect-examples @ ${GDX_COMMIT:0:12}) into ./gdx"
        if ! "$dry_run"; then
            src="$(mktemp -d)"
            curl -fsSL --retry 5 "$GDX_URL" | tar -xz -C "$src"
            cp -r "$src"/*/python/gdx ./gdx
            rm -rf "$src"
        fi
    fi
    # Always exits 0: it prints REAL HARDWARE or FALLBACK SIMULATION.
    run python scripts/test_hardware_read.py
}

if "$dry_run"; then
    echo "WRITE $PWD/.venv/ (virtual environment)"
    echo "RUN python3 -m venv .venv"
    echo "RUN source .venv/bin/activate"
    echo "RUN pip install --upgrade pip"
    echo "RUN pip install -r requirements.txt"
    echo "RUN python scripts/smoke_test.py"
    if "$hardware"; then hardware_setup; fi
    if "$kiosk" || "$service"; then
        python3 "$repo_dir/scripts/pi_kiosk.py" "${installer_args[@]}"
    fi
    exit
fi

echo "=================================================="
echo "  Climate Mesh - Raspberry Pi setup"
echo "=================================================="

# 1. Python virtual environment + core dependencies.
echo "[1/4] Creating virtual environment and installing core dependencies..."
python3 -m venv .venv
# shellcheck disable=SC1091
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt

# 2. Quick verification that the system runs with no sensors.
echo "[2/4] Running smoke test (no sensors required)..."
python scripts/smoke_test.py

# 3. Optional hardware (the Vernier Go Direct Weather sensor over USB).
if "$hardware"; then
    echo "[3/4] Setting up the Vernier Go Direct Weather sensor..."
    hardware_setup
else
    echo "[3/4] Hardware sensors are OPTIONAL. For the Vernier Go Direct Weather"
    echo "      sensor, run this script again with --hardware."
    echo "      (Only when wiring the planned MQ-7 air-quality channel: enable I2C with"
    echo "       sudo raspi-config nonint do_i2c 0)"
fi

# 4. Done.
echo "[4/4] Setup complete."
echo ""
echo "=================================================="
echo "  Ready. To run the demo:"
echo "=================================================="
echo "  Terminal 1:  source .venv/bin/activate && python run.py --mode demo --scenario flood --judge-mode"
echo "  Terminal 2:  source .venv/bin/activate && python -m streamlit run dashboard/app.py"
echo ""
echo "  The dashboard listens on localhost only. To view it from another machine:"
echo "    ssh -L 8501:localhost:8501 pi@<host>   then open http://localhost:8501"
echo ""
echo "  Other scenarios: normal | flood | heatwave | smog | storm"
echo "  Export evidence: python scripts/export_evidence.py"

if "$kiosk" || "$service"; then
    python3 "$repo_dir/scripts/pi_kiosk.py" "${installer_args[@]}"
fi
