"""Every action step we wrote is at a reading age of 9 or below.

The Home Office's design manual recommends "writing for a maximum reading age
of 9, even if you are writing for a specialist audience". The measure, and
why it is the Flesch-Kincaid grade plus 5, is explained in
scripts/reading_age.py. Only the UK government's own health advice for high
air pollution is exempt: it is quoted exactly, so it is never rewritten.
"""

from __future__ import annotations

import pytest

from backend.playbooks import PLAYBOOKS
from scripts.reading_age import OFFICIAL_QUOTATIONS, TARGET_READING_AGE, reading_age, steps
from sensors.daqi import HEALTH_ADVICE

OURS = [(hazard, number, text) for hazard, number, text in steps()
        if text not in OFFICIAL_QUOTATIONS]


@pytest.mark.parametrize("hazard, number, text", OURS,
                         ids=[f"{hazard}-{number}" for hazard, number, _ in OURS])
def test_every_step_we_wrote_is_at_reading_age_9_or_below(hazard, number, text):
    age = reading_age(text)
    assert age <= TARGET_READING_AGE, f"{hazard} step {number} reads at age {age}: {text}"


def test_only_the_governments_own_words_are_exempt_and_they_are_quoted_exactly():
    exempt = [(hazard, number) for hazard, number, text in steps()
              if text in OFFICIAL_QUOTATIONS]
    assert exempt == [("smog", 1), ("smog", 2)]
    assert PLAYBOOKS["smog"][:2] == [HEALTH_ADVICE["High"]["general"],
                                     HEALTH_ADVICE["High"]["at_risk"]]


def test_reading_age_is_the_flesch_kincaid_grade_plus_five():
    # Worked by hand: 8 words in 1 sentence, 11 syllables (grit, or, close,
    # i-cy, paths, steps, and, en-tran-ces):
    # 0.39 * 8 + 11.8 * 11 / 8 - 15.59 = 3.755, plus 5 = 8.755 -> reading age 8.8.
    assert reading_age("Grit or close icy paths, steps and entrances.") == 8.8
    # The measure is not lenient: the official advice reads far above 9.
    assert reading_age(HEALTH_ADVICE["High"]["at_risk"]) > 15
