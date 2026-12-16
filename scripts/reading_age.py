"""Print the reading age of every action step in the playbooks.

Target: the Home Office's design manual recommends "writing for a maximum
reading age of 9, even if you are writing for a specialist audience"
(https://design.homeoffice.gov.uk/accessibility/written-content/readability,
checked 16 December 2026). It points to the readability check in Microsoft
Word, which reports a Flesch-Kincaid grade: a US school grade. A UK reading
age is that grade plus 5, because US children start first grade at about six.

Measure: the Flesch-Kincaid grade as the textstat package computes it,
pinned in requirements.txt so anyone who reruns this gets the same numbers.
Other tools count syllables differently and can differ by a year or so.

Two smog steps are not ours: they quote, word for word, the UK government's
health advice for high and very high air pollution (sensors/daqi.py holds
the text and its link). They are measured and shown, never rewritten.
tests/test_reading_age.py fails if any step we wrote is above the target.

    python scripts/reading_age.py
"""

from __future__ import annotations

import statistics
import sys
from importlib.metadata import version
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import textstat                                   # noqa: E402

from backend.playbooks import PLAYBOOKS           # noqa: E402
from sensors.daqi import HEALTH_ADVICE            # noqa: E402

TARGET_READING_AGE = 9.0
GRADE_TO_AGE = 5.0          # US school grade -> UK reading age
# The government's own words, quoted exactly: measured, never rewritten.
OFFICIAL_QUOTATIONS = (HEALTH_ADVICE["High"]["general"], HEALTH_ADVICE["High"]["at_risk"])

textstat.set_lang("en_US")


def reading_age(text: str) -> float:
    """UK reading age of ``text``: its Flesch-Kincaid grade plus 5."""
    return round(textstat.flesch_kincaid_grade(text) + GRADE_TO_AGE, 1)


def steps() -> list[tuple[str, int, str]]:
    """Every (hazard, step number, text) in the playbooks, in order."""
    return [(hazard, number, text) for hazard, texts in PLAYBOOKS.items()
            for number, text in enumerate(texts, 1)]


def main() -> int:
    rows = [(hazard, number, text, reading_age(text), text in OFFICIAL_QUOTATIONS)
            for hazard, number, text in steps()]
    print(f"{'Playbook':<13}{'Step':>4}{'Age':>7}  {'Whose':<9}Text")
    for hazard, number, text, age, official in rows:
        print(f"{hazard:<13}{number:>4}{age:>7.1f}  {'official' if official else 'ours':<9}{text}")
    ours = [(age, hazard, number) for hazard, number, _, age, official in rows if not official]
    worst = max(ours)
    over = [row for row in ours if row[0] > TARGET_READING_AGE]
    print(f"\nOur {len(ours)} steps: median reading age "
          f"{statistics.median(age for age, *_ in ours):.1f}, highest {worst[0]:.1f} "
          f"({worst[1]} step {worst[2]}); target {TARGET_READING_AGE:.0f} or below: "
          f"{len(ours) - len(over)} of {len(ours)} meet it.")
    for hazard, number, _, age, official in rows:
        if official:
            print(f"Official quotation ({hazard} step {number}): reading age {age:.1f}, "
                  "kept word for word.")
    print(f"Reading age = Flesch-Kincaid grade + 5 (textstat {version('textstat')}, "
          f"cmudict {version('cmudict')}, pyphen {version('pyphen')}).")
    return 1 if over else 0


if __name__ == "__main__":
    raise SystemExit(main())
