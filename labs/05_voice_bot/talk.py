r"""
Stage 5: talk to your voice bot.

It greets you, waits for you to finish speaking, and replies out loud. After
each reply it shows where the silence came from. Say "goodbye" or press Ctrl+C
to end.

Since Stage 7 it can really book: it needs the clinic database and API running
(see README). Test patients are in clinic/seed.py, e.g. John Doe, born May 15th,
1985. Use --no-tools to talk without them.

Tips: use headphones if you can. Without them the mic can pick up the bot's
voice. The bot only listens while it's not talking, so this works either way.

How to run (from the My-Project folder):
    .venv\Scripts\python labs\05_voice_bot\talk.py
    .venv\Scripts\python labs\05_voice_bot\talk.py --end-silence 1.0     # wait longer before replying
    .venv\Scripts\python labs\05_voice_bot\talk.py --from-wav some.wav   # one turn from a recording
"""

import argparse
import time
from pathlib import Path

import numpy as np
from faster_whisper import decode_audio

from voicebot.audio import SAMPLE_RATE
from voicebot.conversation import VoiceBot
from voicebot.listener import Listener, Utterance
from voicebot.llm import Brain
from voicebot.stt import DEFAULT_MODEL, SpeechToText
from voicebot.tools import ClinicTools, describe_tool_call
from voicebot.tts import TextToSpeech


def load(label: str, make):
    """Load one part of the bot and say how long it took."""
    start = time.perf_counter()
    part = make()
    print(f"  {label:<8} ready in {time.perf_counter() - start:.1f} s")
    return part


def main() -> None:
    parser = argparse.ArgumentParser(description="Talk to your voice bot.")
    parser.add_argument("--end-silence", type=float, default=0.7,
                        help="seconds of quiet that mean you've finished (default 0.7)")
    parser.add_argument("--margin", type=float, default=15,
                        help="how many dB above room noise counts as speech (default 15)")
    parser.add_argument("--device", type=int, default=None, help="microphone number (see Stage 1 --list-devices)")
    parser.add_argument("--whisper", default=DEFAULT_MODEL, help=f"speech-to-text model (default {DEFAULT_MODEL})")
    parser.add_argument("--from-wav", type=Path, help="answer one recording instead of using the mic")
    parser.add_argument("--no-play", action="store_true", help="don't play audio (for testing)")
    parser.add_argument("--no-tools", action="store_true",
                        help="talk only, without booking tools (Stage 5); no clinic API needed")
    args = parser.parse_args()

    # Load everything BEFORE the call starts, so no caller waits for it.
    print("Loading the bot:")
    tools = None if args.no_tools else load("clinic", ClinicTools.connect)
    ears = load("ears", lambda: SpeechToText(args.whisper))
    mouth = load("mouth", TextToSpeech)
    brain = load("brain", lambda: Brain(tools=tools, on_tool=lambda *call: print("  " + describe_tool_call(*call))))
    load("internet", brain.warm_up)
    bot = VoiceBot(ears, brain, mouth, play=not args.no_play)

    if args.from_wav:
        # Pretend the caller just finished saying what's in the recording.
        samples = (decode_audio(str(args.from_wav), sampling_rate=SAMPLE_RATE) * 32767).astype(np.int16)
        bot.start_call()
        _, times = bot.respond(Utterance(samples, speech_ended_at=time.perf_counter()))
        print(times.report())
        bot.end_call()
        return

    print("\nMeasuring your room's background noise: please stay quiet for 2 seconds...")
    listener = Listener(device=args.device, margin_db=args.margin, end_seconds=args.end_silence)
    print(f"Room noise is about {listener.noise_db:.0f} dB, so speech means louder than"
          f" {listener.threshold_db:.0f} dB.")
    print("Talk whenever you like. Say 'goodbye' or press Ctrl+C to end.\n")
    try:
        bot.run(listener)
    except KeyboardInterrupt:
        print("\nCall ended.")
    finally:
        listener.close()


if __name__ == "__main__":
    main()
