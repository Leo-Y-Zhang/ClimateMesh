"""Idempotent desktop kiosk files, or headless boot services, called by setup_pi.sh.

Standard library only. ``--headless`` installs the engine, dashboard and street
display as systemd user services that start at boot with nobody logged in
(Raspberry Pi OS Lite, reached over SSH); without it, the desktop kiosk.
"""

from __future__ import annotations

import argparse
import getpass
import json
import re
import shlex
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BEGIN = "# BEGIN climate-mesh-street"
END = "# END climate-mesh-street"
UNITS = ("climate-mesh-engine.service", "climate-mesh-street.service")
DASHBOARD_UNIT = "climate-mesh-dashboard.service"


def remove_block(text: str) -> str:
    return re.sub(
        r"\n" + re.escape(BEGIN) + r"\n.*?" + re.escape(END) + r"\n",
        "",
        text,
        flags=re.DOTALL,
    )


def add_block(text: str, command: str, wayfire: bool = False) -> str:
    text = remove_block(text)
    block = f"\n{BEGIN}\n{command}\n{END}\n"
    if wayfire:
        match = re.search(r"^\[autostart\][ \t]*\r?$", text, re.MULTILINE)
        if match:
            return text[: match.end()] + block + text[match.end() :]
        block = f"\n{BEGIN}\n[autostart]\n{command}\n{END}\n"
    return text + block


def systemd_quote(path: Path) -> str:
    # systemd expands percent specifiers even inside quotes.
    return (
        '"'
        + str(path).replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
        + '"'
    )


def systemd_path(path: Path) -> str:
    # Path settings such as WorkingDirectory= take the path bare: systemd
    # rejects a quoted one as "not absolute". Only % needs escaping.
    return str(path).replace("%", "%%")


def configure(*, uninstall: bool = False, dry_run: bool = False) -> None:
    home = Path.home()
    config = home / ".config"
    state_dir = config / "climate-mesh"
    state_file = state_dir / "kiosk-state.json"
    launcher = state_dir / "street-kiosk.sh"
    unit_dir = config / "systemd/user"
    labwc = config / "labwc/autostart"
    wayfire = config / "wayfire.ini"
    state = json.loads(state_file.read_text()) if state_file.exists() else {}

    def write(path, contents, executable=False):
        print(f"WRITE {path}")
        if not dry_run:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(contents)
            if executable:
                path.chmod(0o755)

    def delete(path):
        print(f"REMOVE {path}")
        if not dry_run:
            path.unlink(missing_ok=True)

    def command(*args):
        print("RUN " + shlex.join(args))
        if not dry_run:
            subprocess.run(args, check=True)

    if uninstall:
        if not state:
            print("No managed kiosk installation found.")
            return
        command("systemctl", "--user", "disable", "--now", *UNITS)
        for path in (unit_dir / UNITS[0], unit_dir / UNITS[1], launcher):
            previous = state["generated"].get(str(path))
            if previous is None:
                delete(path)
            else:
                write(path, previous["text"])
                if not dry_run:
                    path.chmod(previous["mode"])
        for path in (labwc, wayfire):
            if path.exists():
                cleaned = remove_block(path.read_text())
                if not cleaned and not state["existing"][str(path)]:
                    delete(path)
                else:
                    write(path, cleaned)
        delete(state_file)
        command("systemctl", "--user", "daemon-reload")
        return

    if not state:
        state = {
            "existing": {str(p): p.exists() for p in (labwc, wayfire)},
            "generated": {
                str(p): {"text": p.read_text(), "mode": p.stat().st_mode & 0o777}
                if p.exists()
                else None
                for p in (unit_dir / UNITS[0], unit_dir / UNITS[1], launcher)
            },
        }
    write(state_file, json.dumps(state, indent=2) + "\n")
    python = systemd_quote(ROOT / ".venv/bin/python")
    working = systemd_path(ROOT)
    write(
        unit_dir / UNITS[0],
        f"""[Unit]
Description=Climate Mesh engine

[Service]
WorkingDirectory={working}
ExecStart={python} run.py --mode auto
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
""",
    )
    write(
        unit_dir / UNITS[1],
        f"""[Unit]
Description=Climate Mesh street display
After={UNITS[0]}
Wants={UNITS[0]}

[Service]
WorkingDirectory={working}
ExecStart={python} -m streamlit run dashboard/street.py --server.headless true --server.address 127.0.0.1 --server.port 8502
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
""",
    )
    browser = shutil.which("chromium-browser") or shutil.which("chromium") or "chromium"
    flags = (
        "--kiosk --noerrdialogs --disable-infobars --incognito "
        "--check-for-update-interval=31536000 http://127.0.0.1:8502"
    )
    write(
        launcher,
        f"""#!/bin/bash
set -euo pipefail
# Wait at most 60 seconds; do not open an error page before Streamlit starts.
for ((attempt=0; attempt<60; attempt++)); do
    if (echo > /dev/tcp/127.0.0.1/8502) 2>/dev/null; then
        exec {shlex.quote(browser)} {flags}
    fi
    sleep 1
done
echo 'Climate Mesh street display did not open port 8502 within 60 seconds.' >&2
exit 1
""",
        executable=True,
    )
    write(
        labwc,
        add_block(
            labwc.read_text() if labwc.exists() else "",
            shlex.quote(str(launcher)) + " &",
        ),
    )
    # Wayfire invokes autostart commands through a shell.
    write(
        wayfire,
        add_block(
            wayfire.read_text() if wayfire.exists() else "",
            "climate_mesh_street = " + shlex.quote(str(launcher)),
            True,
        ),
    )
    command("systemctl", "--user", "daemon-reload")
    command("systemctl", "--user", "enable", "--now", *UNITS)
    print(
        "Desktop autologin is required. Run: sudo raspi-config nonint do_boot_behaviour B4"
    )
    print("Disable screen blanking: sudo raspi-config nonint do_blanking 1")
    print("No loginctl enable-linger is needed for desktop autologin.")


def headless_units() -> dict[str, str]:
    """Engine, dashboard and street display, all local-only, restarted on failure."""
    python = systemd_quote(ROOT / ".venv/bin/python")
    working = systemd_path(ROOT)
    streamlit = "-m streamlit run {} --server.headless true --server.address 127.0.0.1 --server.port {}"

    def unit(description, command, after=""):
        order = f"After={after}\nWants={after}\n" if after else ""
        return (
            f"[Unit]\nDescription=Climate Mesh {description}\n{order}\n"
            f"[Service]\nWorkingDirectory={working}\nExecStart={python} {command}\n"
            "Restart=on-failure\nRestartSec=5\n\n[Install]\nWantedBy=default.target\n"
        )

    return {
        UNITS[0]: unit("engine", "run.py --mode auto"),
        DASHBOARD_UNIT: unit("dashboard", streamlit.format("dashboard/app.py", 8501), UNITS[0]),
        UNITS[1]: unit("street display", streamlit.format("dashboard/street.py", 8502), UNITS[0]),
    }


def configure_headless(*, uninstall: bool = False, dry_run: bool = False) -> None:
    """Start everything at boot with no desktop login: user services plus linger."""
    config = Path.home() / ".config"
    unit_dir = config / "systemd/user"
    state_file = config / "climate-mesh/service-state.json"
    user = getpass.getuser()

    def command(*args, check=True):
        print("RUN " + shlex.join(args))
        if not dry_run:
            subprocess.run(args, check=check)

    names = list(headless_units())
    if uninstall:
        if not dry_run and not state_file.exists():
            print("No managed service installation found.")
            return
        state = json.loads(state_file.read_text()) if state_file.exists() else {}
        command("systemctl", "--user", "disable", "--now", *names, check=False)
        for name in names:
            print(f"REMOVE {unit_dir / name}")
            if not dry_run:
                (unit_dir / name).unlink(missing_ok=True)
        if not state.get("linger_before", True):
            command("sudo", "loginctl", "disable-linger", user)
        print(f"REMOVE {state_file}")
        if not dry_run:
            state_file.unlink(missing_ok=True)
        command("systemctl", "--user", "daemon-reload")
        return

    if (config / "climate-mesh/kiosk-state.json").exists():
        raise SystemExit("The desktop kiosk is installed; remove it first with "
                         "./setup_pi.sh --kiosk --uninstall")
    if not state_file.exists():
        linger = Path("/var/lib/systemd/linger") / user
        state = {"linger_before": linger.exists()}
        print(f"WRITE {state_file}")
        if not dry_run:
            state_file.parent.mkdir(parents=True, exist_ok=True)
            state_file.write_text(json.dumps(state, indent=2) + "\n")
    for name, text in headless_units().items():
        print(f"WRITE {unit_dir / name}")
        print("      " + next(line for line in text.splitlines() if line.startswith("ExecStart=")))
        if not dry_run:
            unit_dir.mkdir(parents=True, exist_ok=True)
            (unit_dir / name).write_text(text)
    # User services start at boot only for a lingering user; enabling it for
    # yourself over SSH needs admin rights, hence sudo.
    command("sudo", "loginctl", "enable-linger", user)
    command("systemctl", "--user", "daemon-reload")
    command("systemctl", "--user", "enable", "--now", *names)
    print("Dashboard: http://127.0.0.1:8501 and street display: http://127.0.0.1:8502 "
          "on the Pi; from a laptop: ssh -L 8501:127.0.0.1:8501 -L 8502:127.0.0.1:8502 <user>@<pi>")
    print("Plugged the sensor in after boot? systemctl --user restart climate-mesh-engine")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--uninstall", action="store_true")
    parser.add_argument("--headless", action="store_true",
                        help="boot services for a Pi with no desktop, instead of the kiosk")
    args = parser.parse_args()
    if args.headless:
        configure_headless(uninstall=args.uninstall, dry_run=args.dry_run)
    else:
        configure(uninstall=args.uninstall, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
