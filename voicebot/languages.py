"""
Which language is this text in, and so which voice should say it? (Stage 12: Hindi and Hinglish)

We tell the languages apart by their SCRIPT, the alphabet they're written in:
    Devanagari (नमस्ते)  -> Hindi   -> the Hindi voice
    Latin (hello)         -> English -> the English voice

What testing showed:
- Each sentence goes to ONE voice. The Hindi voice reads English words inside a Hindi
  sentence itself, with English sounds ("डॉक्टर Mehta के साथ" comes out fine), which is
  more natural than switching voices halfway through a sentence.
- Hindi written in English letters ("theek hai") is read badly by BOTH voices, with
  English sounds ("theek" gets an English "th"). That's why the brain is told to write
  Hindi in Devanagari.
"""

import re

DEVANAGARI = re.compile(r"[\u0900-\u097F]")
ARABIC = re.compile(r"[\u0600-\u06FF]")  # Urdu script: Whisper sometimes writes Hindi speech in it


def language_of(text: str) -> str:
    """ "hi" if the text has any Devanagari in it, otherwise "en"."""
    return "hi" if DEVANAGARI.search(text) else "en"


LANGUAGE_NAMES = {"en": "English", "hi": "Hindi"}


def for_the_brain(said: str, language: str) -> str:
    """
    The caller's words plus a note saying which language they were SPOKEN in (from Whisper):
        "Which days does Dr. Wong work?" -> "Which days does Dr. Wong work? [spoken in English]"
    Without it, a model that had been talking Hindi answered an English question in Hindi:
    a note on THIS message is much harder to miss than a rule at the top of the prompt.
    """
    return f"{said} [spoken in {LANGUAGE_NAMES.get(language, 'English')}]"
