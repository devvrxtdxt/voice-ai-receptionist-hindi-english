"""
Clean up text before the mouth says it.

LLMs write for screens: markdown, emoji, computer dates, short forms. Piper reads
exactly what it's given, so "**Done!** ✅" comes out as "asterisk asterisk done
exclamation asterisk asterisk white heavy check mark". Each rule below fixes a
problem found by labs/03_mouth/round_trip.py.

Rule of thumb: only convert text that has ONE clear meaning.
- "2026-07-30" can only mean July 30th, 2026 (it's a standard format), so we convert it.
- "05/06/1985" is May 6th in the US but June 5th in India, so we leave it alone.
  Guessing wrong would read out the wrong birth date. The fix for that belongs in
  the brain's instructions (Stage 4): "write dates in words".
"""

import re
import unicodedata
from datetime import date

MONTHS = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]
TITLES = {"Dr.": "Doctor", "Mr.": "Mister", "Mrs.": "Missus", "Prof.": "Professor"}
# Look-alike characters LLMs like to write: special hyphens and "no-break" spaces.
# A non-breaking hyphen in "twenty\u2011eighth" made Piper pause mid-word (found in Stage 9).
LOOKALIKES = str.maketrans({"\u2010": "-", "\u2011": "-", "\u00a0": " ", "\u2007": " ", "\u202f": " "})


def ordinal(n: int) -> str:
    """1 -> 1st, 2 -> 2nd, 3 -> 3rd, 11 -> 11th, 22 -> 22nd."""
    if 11 <= n % 100 <= 13:  # 11th, 12th, 13th break the pattern below
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def spoken_date(year: int, month: int, day: int) -> str | None:
    """(2026, 7, 30) -> "July 30th, 2026". None if the date doesn't exist."""
    try:
        date(year, month, day)
    except ValueError:
        return None
    return f"{MONTHS[month - 1]} {ordinal(day)}, {year}"


def spoken_time(hour: int, minute: int) -> str:
    """(14, 30) -> "2:30 PM", (10, 0) -> "10 AM"."""
    suffix = "AM" if hour < 12 else "PM"
    hour12 = hour % 12 or 12
    return f"{hour12} {suffix}" if minute == 0 else f"{hour12}:{minute:02d} {suffix}"


def digit_by_digit(number: str) -> str:
    """"3313" -> "3 3 1 3", so it's read as "three three one three"."""
    return " ".join(number)


def _iso_timestamp(m: re.Match) -> str:
    # The time zone (like the Z, meaning UTC) is dropped: the mouth can't convert
    # time zones. By Stage 7, the booking tools give the brain clinic-local times.
    when = spoken_date(int(m["y"]), int(m["mo"]), int(m["d"]))
    if when is None:
        return m[0]
    return f"{when} at {spoken_time(int(m['h']), int(m['mi']))}"


def _iso_date(m: re.Match) -> str:
    return spoken_date(int(m["y"]), int(m["mo"]), int(m["d"])) or m[0]


def _minutes(m: re.Match) -> str:
    return f"{m[1]} minute" if m[1] == "1" else f"{m[1]} minutes"


def prepare_for_speech(text: str, language: str = "en") -> str:
    """
    Turn text written for a screen into text Piper reads naturally.

    language="hi" (Stage 12) skips the English-only rules (dates, titles, times, "min"):
    they would put English words like "PM" or "Doctor" into a Hindi sentence.
    """
    # 0. Plain hyphens and spaces instead of their look-alikes.
    text = text.translate(LOOKALIKES)

    # 1. Emoji and other picture symbols (and their add-ons, like skin tones):
    #    Piper reads their names out loud ("white heavy check mark").
    text = "".join(c for c in text if unicodedata.category(c) not in ("So", "Sk") and c not in "\u200d\ufe0f")

    # 2. Markdown formatting. "#3313" means "number 3313", so handle that first.
    text = re.sub(r"#\s*(\d)", r"number \1", text)
    text = re.sub(r"^\s*(?:[-•>]|\d+\.)\s+", "", text, flags=re.MULTILINE)  # bullets, quotes, numbered lists
    text = re.sub(r"[*`#_]+", " ", text)

    if language == "en":
        # 3. Computer dates and times: 2026-07-30T10:00:00Z, then 2026-07-30.
        text = re.sub(
            r"\b(?P<y>\d{4})-(?P<mo>\d{2})-(?P<d>\d{2})T(?P<h>\d{2}):(?P<mi>\d{2})"
            r"(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?\b",
            _iso_timestamp,
            text,
        )
        text = re.sub(r"\b(?P<y>\d{4})-(?P<mo>\d{2})-(?P<d>\d{2})\b", _iso_date, text)

        # 4. Titles. The "." in "Dr." made Piper end the sentence: "with doctor." (pause) "Emily Wong."
        #    Also handles a missing space: "Dr.Smith" -> "Doctor Smith".
        for short, full in TITLES.items():
            text = re.sub(rf"\b{re.escape(short)}\s*(?=[A-Za-z])", full + " ", text)

        # 5. Times. "9:00 AM" was read as "nine zero zero A M".
        text = re.sub(r"\b(\d{1,2}):00(?=\s*[AaPp]\.?[Mm]\b)", r"\1", text)  # 9:00 AM -> 9 AM
        text = re.sub(  # 24-hour times without AM/PM: 14:00 -> 2 PM, 14:30 -> 2:30 PM
            r"\b([01]?\d|2[0-3]):([0-5]\d)\b(?!\s*[AaPp]\.?[Mm]\b)",
            lambda m: spoken_time(int(m[1]), int(m[2])) if int(m[1]) >= 13 or int(m[1]) == 0 else m[0],
            text,
        )
        text = re.sub(r"\b(\d{1,2}):00\b", r"\1 o'clock", text)  # 10:00 with no AM/PM -> 10 o'clock

        # 6. Short forms after numbers: "15 min" was read as "fifteen min".
        text = re.sub(r"\b(\d+)\s*mins?\b", _minutes, text)

    # 7. IDs and phone numbers are read digit by digit, the way people say them.
    text = re.sub(r"\b(ID|number)(\s+is)?\s+(\d{3,})\b",
                  lambda m: f"{m[1]}{m[2] or ''} {digit_by_digit(m[3])}", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(\d{3})-(\d{3})-(\d{4})\b",
                  lambda m: ", ".join(digit_by_digit(g) for g in m.groups()), text)
    text = re.sub(r"\b(\d{3})-(\d{4})\b",
                  lambda m: ", ".join(digit_by_digit(g) for g in m.groups()), text)

    # 8. Tidy the spaces left behind.
    text = re.sub(r"\s+([.,!?।])", r"\1", text)
    return re.sub(r"\s+", " ", text).strip()
