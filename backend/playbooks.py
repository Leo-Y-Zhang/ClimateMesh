"""Community action playbooks.

Every alert carries a plain-English suggested action so a non-technical user (a
school receptionist, a site manager) knows what to *do*, not just that a number
went up. Keyed by alert type.
"""

from __future__ import annotations

PLAYBOOKS: dict[str, list[str]] = {
    # Raised when one node reports a hazard that none of its neighbours can
    # see. The action is to check the equipment, never to act on the hazard.
    "sensor-check": [
        "Check the node itself before acting: look for a blocked, wet, "
        "knocked or unplugged sensor.",
        "Compare it with the nearest agreeing node on the Live Map; if they "
        "disagree, trust the neighbours.",
        "If the reading is genuine and persists, treat it as a local hazard "
        "and follow that hazard's actions.",
    ],
    "flood": [
        "Check and clear nearby drains and gullies.",
        "Inspect low-lying paths and entrances for standing water.",
        "Review the evacuation route and move valuables off the ground floor.",
    ],
    "heatwave": [
        "Open designated cooling spaces and provide drinking water.",
        "Check on vulnerable students and staff.",
        "Reduce or reschedule outdoor sports and PE.",
    ],
    # Steps 1 and 2 follow the UK health advice for the Daily Air Quality
    # Index (gov.uk, "Health advice for the Daily Air Quality Index"); the
    # alert text quotes the advice for the band actually reached.
    "smog": [
        "Anyone experiencing symptoms should try to reduce their exposure to air "
        "pollution, especially during strenuous exercise outdoors.",
        "Adults and children with lung or heart conditions, and older people, should "
        "adapt physically demanding activities outdoors, especially if symptoms get worse.",
        "Close windows on the road-facing side of the building and notify the site team.",
    ],
    "storm": [
        "Secure loose outdoor equipment and signage.",
        "Keep clear of trees, scaffolding, and temporary structures.",
        "Monitor for power interruptions and check the building perimeter.",
    ],
    "cold": [
        "Grit or close icy paths, steps and entrances.",
        "Check heating is working and keep vulnerable students and staff warm.",
        "Check on elderly neighbours and anyone sleeping outdoors.",
    ],
    "risk": [
        "Review the affected node on the dashboard and follow the playbook "
        "for the hazard shown as its main contributor.",
        "Check when the reading was last updated and which data source it uses.",
        "Keep monitoring the display; report a persistent concern to the site team.",
    ],
}


def playbook_for(alert_type: str) -> list[str]:
    """Return the suggested-action steps for an alert type (empty if unknown)."""
    return PLAYBOOKS.get(alert_type, PLAYBOOKS.get("risk", []))


def playbook_text(alert_type: str) -> str:
    """One-line joined version of the playbook for compact display/storage."""
    steps = playbook_for(alert_type)
    return " ".join(f"({i+1}) {s}" for i, s in enumerate(steps))
