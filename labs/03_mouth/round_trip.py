r"""
Stage 3, script 3: test the mouth with the ears.

Piper says each tricky sentence, Whisper listens to it, and we compare.
If the ears hear something different from what we meant, a caller would too.
The sentences are the kind of text an LLM writes when booking appointments.

How to run (from the My-Project folder):
    .venv\Scripts\python labs\03_mouth\round_trip.py          # with the text cleanup
    .venv\Scripts\python labs\03_mouth\round_trip.py --raw    # without it, to see the problems
"""

import argparse

from voicebot.audio import SAMPLE_RATE, resample
from voicebot.speech_text import prepare_for_speech
from voicebot.stt import SpeechToText
from voicebot.tts import TextToSpeech

TRICKY = [
    ("Doctor title", "Your appointment is with Dr. Emily Wong."),
    ("Times", "I have 9:00 AM, 11:30 AM, or 2:00 PM available."),
    ("Computer date", "Your appointment is on 2026-07-30."),
    ("Computer timestamp", "Your slot is 2026-07-30T10:00:00Z."),
    ("US date", "Your date of birth is 05/15/1985."),
    ("Appointment ID", "Your appointment ID is 3313."),
    ("Phone number", "Call us at 555-0101."),
    ("Short forms", "Please arrive 15 min early & bring your ID."),
    ("Markdown", "**Confirmed!** Your booking is set."),
    ("Emoji", "Booking confirmed \u2705"),
]


def main() -> None:
    parser = argparse.ArgumentParser(description="Test the mouth with the ears.")
    parser.add_argument("--raw", action="store_true", help="skip the text cleanup (prepare_for_speech)")
    args = parser.parse_args()
    clean = not args.raw

    print("Loading the mouth and the ears...")
    mouth = TextToSpeech()
    ears = SpeechToText(hint=None)  # no topic hint: we want a neutral listener
    print()

    for label, text in TRICKY:
        sentences = list(mouth.stream(text, clean))
        phonemes = " | ".join(s.phonemes for s in sentences)  # " | " marks where Piper split sentences
        audio = mouth.speak(text, clean)
        # The mouth makes 22,050 samples a second; the ears expect 16,000.
        heard = ears.transcribe(resample(audio, mouth.sample_rate, SAMPLE_RATE)).text
        print(f"== {label}")
        print(f"  written : {text}")
        if clean:
            print(f"  cleaned : {prepare_for_speech(text)}")
        print(f"  phonemes: {phonemes}")
        print(f"  heard   : {heard}\n")


if __name__ == "__main__":
    main()
