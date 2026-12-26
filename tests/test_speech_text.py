r"""
Automatic checks for voicebot/speech_text.py.

Run all tests (from the My-Project folder):
    .venv\Scripts\python -m pytest

Each pair is (what the LLM might write, what the mouth should be given).
If a later change breaks a rule, this file says exactly which one.
"""

import pytest

from voicebot.speech_text import ordinal, prepare_for_speech

CASES = [
    # Times
    ("I have 9:00 AM, 11:30 AM, or 2:00 PM available.", "I have 9 AM, 11:30 AM, or 2 PM available."),
    ("Meet at 14:00 or 14:30.", "Meet at 2 PM or 2:30 PM."),
    ("Open from 10:00 to 17:00.", "Open from 10 o'clock to 5 PM."),
    ("Is 00:30 okay?", "Is 12:30 AM okay?"),
    ("11:30", "11:30"),
    # Computer dates
    ("Your appointment is on 2026-07-30.", "Your appointment is on July 30th, 2026."),
    ("Your slot is 2026-07-30T10:00:00Z.", "Your slot is July 30th, 2026 at 10 AM."),
    ("2026-02-30 is not a real date.", "2026-02-30 is not a real date."),
    # Ambiguous dates are left alone on purpose (May 6th or June 5th?)
    ("It's 05/06/1985.", "It's 05/06/1985."),
    # Titles
    ("Dr.Smith and Dr. Smith and Mrs. Doe.", "Doctor Smith and Doctor Smith and Missus Doe."),
    # Numbers read digit by digit
    ("Your appointment ID is 3313.", "Your appointment ID is 3 3 1 3."),
    ("Appointment #3313.", "Appointment number 3 3 1 3."),
    ("Appointment #42.", "Appointment number 42."),  # short numbers read normally: "forty-two"
    ("Call us at 555-0101.", "Call us at 5 5 5, 0 1 0 1."),
    # Short forms
    ("Wait 1 min, then 10 mins.", "Wait 1 minute, then 10 minutes."),
    # Screen-only formatting
    ("**Confirmed!** Your booking is set. ✅", "Confirmed! Your booking is set."),
    ("- First\n- `Second`", "First Second"),
    ("Great job 👍🏽 see you!", "Great job see you!"),
    # Look-alike hyphens and spaces that LLMs write
    ("December twenty\u2011eighth at 10:00\u202fAM", "December twenty-eighth at 10 AM"),
]


@pytest.mark.parametrize("written, spoken", CASES)
def test_prepare_for_speech(written, spoken):
    assert prepare_for_speech(written) == spoken


def test_ordinal():
    got = [ordinal(n) for n in (1, 2, 3, 4, 11, 12, 13, 21, 22, 23, 101, 111)]
    assert got == ["1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "22nd", "23rd", "101st", "111th"]
