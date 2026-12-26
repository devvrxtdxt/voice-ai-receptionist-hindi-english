r"""
Stage 2, script 2: talk, and watch your words appear.

Records from your mic, transcribes right away, and repeats.

How to run (from the My-Project folder):
    .venv\Scripts\python labs\02_ears\listen.py
    .venv\Scripts\python labs\02_ears\listen.py --seconds 3 --model tiny.en
"""

import argparse

from voicebot.audio import record
from voicebot.stt import DEFAULT_MODEL, SpeechToText


def main() -> None:
    parser = argparse.ArgumentParser(description="Talk, and watch your words appear.")
    parser.add_argument("--seconds", type=float, default=5, help="how long each recording is (default 5)")
    parser.add_argument("--model", default=DEFAULT_MODEL, help=f"Whisper model (default {DEFAULT_MODEL})")
    parser.add_argument("--device", type=int, default=None, help="microphone number (see Stage 1 --list-devices)")
    args = parser.parse_args()

    # Load the model BEFORE the loop: once, not every time you speak.
    print(f"Loading the '{args.model}' model...")
    ears = SpeechToText(args.model)
    print(f"Ready (loaded in {ears.load_seconds:.1f} s).\n")

    try:
        while True:
            input("Press Enter to record (Ctrl+C to quit)... ")
            samples = record(args.seconds, args.device)
            result = ears.transcribe(samples)
            heard = result.text or "(nothing)"
            print(f'Heard: "{heard}"   [{result.seconds_taken:.2f} s to transcribe]\n')
    except KeyboardInterrupt:
        print("\nBye!")


if __name__ == "__main__":
    main()
