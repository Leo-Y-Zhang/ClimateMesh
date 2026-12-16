"""Community action playbooks.

Every alert carries a plain-English suggested action so a non-technical user (a
school receptionist, a site manager) knows what to *do*, not just that a number
went up. Keyed by alert type.

Every step we wrote is at a reading age of 9 or below, the most the Home
Office's design manual recommends; tests/test_reading_age.py measures each one
and scripts/reading_age.py prints the table. The only exceptions are two smog
steps that quote the government's own health advice word for word.
"""

from __future__ import annotations

from sensors.daqi import HEALTH_ADVICE

PLAYBOOKS: dict[str, list[str]] = {
    # Raised when one node reports a hazard that none of its neighbours can
    # see. The action is to check the equipment, never to act on the hazard.
    "sensor-check": [
        "Check the node before you act. Look for a sensor that is blocked, wet, "
        "knocked or unplugged.",
        "Compare it with the nearest nodes on the Live Map. If they disagree, "
        "trust the neighbours.",
        "If the reading is real and stays, treat it as a hazard. Follow the steps "
        "for that hazard.",
    ],
    "flood": [
        "Check and clear nearby drains and gullies.",
        "Look for standing water on low paths and at the doors.",
        "Check the way out is clear. Move valuables off the ground floor.",
    ],
    "heatwave": [
        "Open the cool rooms you planned. Put out drinking water.",
        "Check on students and staff who are most at risk.",
        "Cut back or move outdoor sport and PE to a cooler time.",
    ],
    # Steps 1 and 2 are the UK government's own health advice for high and
    # very high air pollution, quoted word for word from sensors/daqi.py (which
    # holds the link), so they are never reworded here. The alert text quotes
    # the advice for the band actually reached.
    "smog": [
        HEALTH_ADVICE["High"]["general"],
        HEALTH_ADVICE["High"]["at_risk"],
        "Close the windows that face the road, and tell the site team.",
    ],
    "storm": [
        "Tie down or bring in loose things outside, such as bins and signs.",
        "Keep away from trees and scaffolding. Keep away from tents and other "
        "things put up for a short time.",
        "Watch for power cuts. Walk round the building and check the outside.",
    ],
    "cold": [
        "Grit or close icy paths, steps and entrances.",
        "Check the heating works. Keep students and staff who are at risk warm.",
        "Check on older people who live near you. Check on anyone who sleeps outside.",
    ],
    "risk": [
        "Open this node on the dashboard. Follow the steps for the hazard that "
        "drives its score.",
        "Check how old the reading is and where it came from.",
        "Keep watching the screen. If it stays high, tell the site team.",
    ],
}


def playbook_for(alert_type: str) -> list[str]:
    """Return the suggested-action steps for an alert type (empty if unknown)."""
    return PLAYBOOKS.get(alert_type, PLAYBOOKS.get("risk", []))


def playbook_text(alert_type: str) -> str:
    """One-line joined version of the playbook for compact display/storage."""
    steps = playbook_for(alert_type)
    return " ".join(f"({i+1}) {s}" for i, s in enumerate(steps))
