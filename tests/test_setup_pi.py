"""setup_pi.sh's hardware and headless-service options, previewed with --dry-run."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or not shutil.which("bash"),
    reason="setup_pi.sh needs bash on Linux",
)


def dry_run(tmp_path, monkeypatch, *args):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    result = subprocess.run(
        ["bash", str(ROOT / "setup_pi.sh"), *args, "--dry-run"],
        cwd=tmp_path, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert not list(home.iterdir()), "a dry run must write nothing"
    assert not (tmp_path / ".venv").exists()
    return result.stdout


def test_hardware_installs_driver_helper_and_usb_permission(tmp_path, monkeypatch):
    out = dry_run(tmp_path, monkeypatch, "--hardware")
    assert "pip install godirect" in out
    # The gdx helper is not on PyPI: fetched from Vernier at a pinned commit.
    assert "godirect-examples" in out and "gdx" in out
    # Headless and service runs have no seat ACL, so the USB node needs a rule.
    assert "/etc/udev/rules.d/99-vernier.rules" in out
    assert 'ATTRS{idVendor}=="08f7"' in out
    assert "scripts/test_hardware_read.py" in out


def test_service_starts_engine_and_both_dashboards_at_boot(tmp_path, monkeypatch):
    out = dry_run(tmp_path, monkeypatch, "--service")
    for unit in ("climate-mesh-engine.service", "climate-mesh-dashboard.service",
                 "climate-mesh-street.service"):
        assert unit in out
    assert "--server.port 8501" in out and "--server.port 8502" in out
    assert "--server.address 127.0.0.1" in out
    # With no desktop login, user services only start at boot with linger.
    assert "loginctl enable-linger" in out
    assert "systemctl --user enable --now" in out
    assert "labwc" not in out and "wayfire" not in out


def test_service_uninstall_previews_removal(tmp_path, monkeypatch):
    out = dry_run(tmp_path, monkeypatch, "--service", "--uninstall")
    assert "systemctl --user disable --now" in out
    assert "climate-mesh-dashboard.service" in out


def test_kiosk_and_service_are_exclusive(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    result = subprocess.run(
        ["bash", str(ROOT / "setup_pi.sh"), "--kiosk", "--service", "--dry-run"],
        cwd=tmp_path, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 2


def _working_directories(unit_dir: Path) -> dict[str, str]:
    found = {}
    for unit in sorted(unit_dir.glob("climate-mesh-*.service")):
        line = next(l for l in unit.read_text().splitlines()
                    if l.startswith("WorkingDirectory="))
        found[unit.name] = line.split("=", 1)[1]
    return found


@pytest.mark.parametrize("headless", [True, False], ids=["service", "kiosk"])
def test_units_have_a_working_directory_systemd_accepts(tmp_path, monkeypatch, headless):
    # On the real Pi systemd refused every unit: 'WorkingDirectory= path is
    # not absolute: "/home/..."'. It takes the path bare, never quoted.
    from scripts import pi_kiosk

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: None)
    if headless:
        pi_kiosk.configure_headless()
    else:
        pi_kiosk.configure()
    found = _working_directories(tmp_path / ".config/systemd/user")
    assert len(found) == (3 if headless else 2)
    for name, path in found.items():
        assert path == str(pi_kiosk.ROOT), (name, path)


def test_working_directory_escapes_percent_for_systemd():
    from scripts.pi_kiosk import systemd_path

    assert systemd_path(Path("/home/a b/100%/cm")) == "/home/a b/100%%/cm"
