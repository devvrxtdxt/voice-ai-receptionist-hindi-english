r"""
Stage 3, script 1: make the computer say something.

Shows the phonemes (speech sounds) Piper uses for each sentence, how fast it
starts talking, and plays it while the rest is still being made.

How to run (from the My-Project folder):
    .venv\Scripts\python labs\03_mouth\say.py
    .venv\Scripts\python labs\03_mouth\say.py "Your appointment is confirmed."
    .venv\Scripts\python labs\03_mouth\say.py --speed 1.3          # talk faster
    .venv\Scripts\python labs\03_mouth\say.py --wrong-rate         # play at the ears' 16,000/s
    .venv\Scripts\python labs\03_mouth\say.py --save greeting      # also save a WAV file
"""

import argparse
import time
from pathlib import Path

import numpy as np

from voicebot.audio import SAMPLE_RATE, play, play_stream, save_wav
from voicebot.speech_text import prepare_for_speech
from voicebot.tts import DEFAULT_VOICE, TextToSpeech

DEFAULT_TEXT = "Hi, thanks for calling the clinic. How can I help you today?"
OUTPUT_DIR = Path(__file__).parent / "output"


def main() -> None:
    parser = argparse.ArgumentParser(description="Make the computer say something.")
    parser.add_argument("text", nargs="?", default=DEFAULT_TEXT, help="what to say")
    parser.add_argument("--voice", default=DEFAULT_VOICE, help=f"Piper voice (default {DEFAULT_VOICE})")
    parser.add_argument("--speed", type=float, default=1.0, help="1.0 = normal, 1.3 = 30%% faster")
    parser.add_argument("--save", metavar="NAME", help="also save as output\\NAME.wav")
    parser.add_argument("--wrong-rate", action="store_true",
                        help="play at 16,000/s instead of the voice's 22,050/s, to hear what goes wrong")
    parser.add_argument("--no-play", action="store_true", help="measure only, don't play")
    args = parser.parse_args()

    print(f"Loading the '{args.voice}' voice...")
    mouth = TextToSpeech(args.voice, speed=args.speed)
    print(f"Loaded and warmed up in {mouth.load_seconds:.1f} s ({mouth.sample_rate:,} samples per second)\n")

    cleaned = prepare_for_speech(args.text)
    if cleaned != args.text:
        print(f"Cleaned for speech: {cleaned}\n")

    # 1. Make the audio, one sentence at a time, and look at the phonemes.
    start = time.perf_counter()
    sentences = list(mouth.stream(args.text))
    total = time.perf_counter() - start
    for i, sentence in enumerate(sentences, 1):
        seconds = len(sentence.samples) / mouth.sample_rate
        print(f"Sentence {i}: ready after {sentence.ready_after:.2f} s, {seconds:.2f} s of speech")
        print(f"  phonemes: {sentence.phonemes}")

    audio = np.concatenate([s.samples for s in sentences])
    audio_seconds = len(audio) / mouth.sample_rate
    print(f"\nFirst sentence ready after: {sentences[0].ready_after:.2f} s  <- what a caller waits for")
    print(f"Whole reply ready after   : {total:.2f} s")
    print(f"Length of speech          : {audio_seconds:.2f} s")
    print(f"Real-time factor          : {total / audio_seconds:.2f}  (below 1.0 = faster than real time)")

    if args.save:
        path = OUTPUT_DIR / f"{args.save}.wav"
        save_wav(audio, path, mouth.sample_rate)
        print(f"Saved to {path}")

    # 2. Play it. (We already made the audio above to measure it; play_stream
    #    makes it again so you hear streaming the way the bot will do it.)
    if args.no_play:
        return
    if args.wrong_rate:
        print(f"\nPlaying at {SAMPLE_RATE:,}/s instead of {mouth.sample_rate:,}/s...")
        play(audio, SAMPLE_RATE)
    else:
        print("\nPlaying...")
        play_stream((s.samples for s in mouth.stream(args.text)), mouth.sample_rate)


if __name__ == "__main__":
    main()
