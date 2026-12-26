r"""
Stage 2, script 1: turn a recording into text.

How to run (from the My-Project folder):
    .venv\Scripts\python labs\02_ears\transcribe.py                       # your Stage 1 recording
    .venv\Scripts\python labs\02_ears\transcribe.py labs\02_ears\test_audio\sample_booking_request.wav
    .venv\Scripts\python labs\02_ears\transcribe.py --model tiny.en       # try a smaller model
"""

import argparse
from pathlib import Path

from faster_whisper import decode_audio

from voicebot.audio import SAMPLE_RATE
from voicebot.stt import CLINIC_HINT, DEFAULT_MODEL, SpeechToText

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_FILE = PROJECT_ROOT / "labs" / "01_audio" / "recordings" / "my_voice.wav"


def main() -> None:
    parser = argparse.ArgumentParser(description="Turn a recording into text.")
    parser.add_argument("path", nargs="?", type=Path, default=DEFAULT_FILE, help="audio file to transcribe")
    parser.add_argument("--model", default=DEFAULT_MODEL, help=f"Whisper model (default {DEFAULT_MODEL})")
    parser.add_argument("--beam-size", type=int, default=1, help="1 = fastest; 5 = more careful")
    parser.add_argument("--no-hint", action="store_true", help="don't tell Whisper the topic (clinic calls)")
    args = parser.parse_args()

    if not args.path.exists():
        raise SystemExit(f"File not found: {args.path}")

    # 1. Load the model once. The first run downloads it, so it takes longer.
    print(f"Loading the '{args.model}' model (the first time, it downloads)...")
    ears = SpeechToText(args.model, hint=None if args.no_hint else CLINIC_HINT)
    print(f"Loaded in {ears.load_seconds:.1f} s\n")

    # 2. Read the file. decode_audio handles any audio format and sample rate,
    #    and returns 16 kHz decimals between -1 and 1: exactly what Whisper wants.
    audio = decode_audio(str(args.path), sampling_rate=SAMPLE_RATE)

    # 3. Transcribe.
    result = ears.transcribe(audio, beam_size=args.beam_size)

    print(f'Heard: "{result.text}"\n')
    print("Pieces with timestamps:")
    for start, end, words in result.segments:
        print(f"  {start:5.2f}s -> {end:5.2f}s  {words}")
    print(f"\nAudio length     : {result.audio_seconds:.2f} s")
    print(f"Time to transcribe: {result.seconds_taken:.2f} s")
    print(f"Real-time factor : {result.real_time_factor:.2f}  (below 1.0 = faster than real time)")


if __name__ == "__main__":
    main()
