r"""
Stage 3, script 2: why voice bots speak one sentence at a time.

Compares two ways to say a long reply:
  A. Wait:   make ALL the audio, then start playing.
  B. Stream: start playing the first sentence while the rest is still being made.
The caller doesn't care how long the whole reply takes to make. They care how
long the silence is before the bot starts talking.

How to run (from the My-Project folder):
    .venv\Scripts\python labs\03_mouth\stream_vs_wait.py           # measure only
    .venv\Scripts\python labs\03_mouth\stream_vs_wait.py --play    # also hear both
"""

import argparse
import time

from voicebot.audio import play, play_stream
from voicebot.tts import TextToSpeech

LONG_REPLY = (
    "Thanks, John, your identity is verified. "
    "Doctor Emily Wong has openings on Monday at nine, eleven thirty, and two in the afternoon. "
    "Each appointment lasts thirty minutes. "
    "Please arrive ten minutes early and bring your insurance card. "
    "Which time works best for you?"
)


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare waiting vs streaming.")
    parser.add_argument("--play", action="store_true", help="play both versions so you can hear the difference")
    args = parser.parse_args()

    mouth = TextToSpeech()  # it warms itself up, so the timings below are fair
    print(f'Reply ({len(LONG_REPLY.split())} words):\n  "{LONG_REPLY}"\n')

    # A. Wait for everything.
    start = time.perf_counter()
    audio = mouth.speak(LONG_REPLY)
    wait_silence = time.perf_counter() - start
    if args.play:
        print("A. Waiting for the whole reply, then playing...")
        play(audio, mouth.sample_rate)

    # B. Stream sentence by sentence. Without --play, just time the first sentence.
    if args.play:
        print("B. Streaming: playing each sentence as soon as it's ready...")
        stream_silence = play_stream((s.samples for s in mouth.stream(LONG_REPLY)), mouth.sample_rate)
    else:
        stream_silence = next(iter(mouth.stream(LONG_REPLY))).ready_after

    speech_seconds = len(audio) / mouth.sample_rate
    print(f"\nLength of the spoken reply      : {speech_seconds:.1f} s")
    print(f"A. Silence before speaking (wait)  : {wait_silence:.2f} s")
    print(f"B. Silence before speaking (stream): {stream_silence:.2f} s")
    print(f"Streaming starts talking {wait_silence / stream_silence:.1f}x sooner.")


if __name__ == "__main__":
    main()
