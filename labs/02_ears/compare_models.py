r"""
Stage 2, script 3: compare Whisper models on speed and accuracy.

For each model it measures load time, transcription time, real-time factor, and
word error rate (how many words it got wrong).

How to run (from the My-Project folder):
    .venv\Scripts\python labs\02_ears\compare_models.py
    .venv\Scripts\python labs\02_ears\compare_models.py --models tiny.en small.en
    .venv\Scripts\python labs\02_ears\compare_models.py my.wav --expected "the words I said"
"""

import argparse
import re
import statistics
from pathlib import Path

from faster_whisper import decode_audio

from voicebot.audio import SAMPLE_RATE
from voicebot.stt import CLINIC_HINT, SpeechToText

TEST_AUDIO = Path(__file__).parent / "test_audio"
DEFAULT_FILE = TEST_AUDIO / "sample_booking_request.wav"

# The words in the test recordings (from the original project's generate_fixtures.py)
KNOWN_TEXT = {
    "sample_greeting.wav": "Hello! What services does the medical clinic offer?",
    "sample_booking_request.wav": (
        "Hello, my name is John Doe, born January 1st 1990. "
        "I would like to check available appointments."
    ),
}

DEFAULT_MODELS = ["tiny.en", "base.en", "distil-small.en"]


def words_of(text: str) -> list[str]:
    """Lowercase and drop punctuation, so "Hello," and "hello" count as the same word."""
    return re.sub(r"[^a-z0-9' ]", " ", text.lower()).split()


def word_error_rate(expected: str, heard: str) -> float:
    """
    Word error rate (WER): the standard accuracy score for speech-to-text.

    WER = (words swapped + words missed + words added) / words expected

    We find the smallest number of those fixes that turns what was heard into
    what was expected, using a table (an "edit distance"):
    table[i][j] = fewest fixes to match the first i expected words
                  with the first j heard words.
    """
    ref, hyp = words_of(expected), words_of(heard)
    table = [[0] * (len(hyp) + 1) for _ in range(len(ref) + 1)]
    for i in range(len(ref) + 1):
        table[i][0] = i  # heard nothing: every expected word was missed
    for j in range(len(hyp) + 1):
        table[0][j] = j  # expected nothing: every heard word was added
    for i in range(1, len(ref) + 1):
        for j in range(1, len(hyp) + 1):
            same = ref[i - 1] == hyp[j - 1]
            table[i][j] = min(
                table[i - 1][j] + 1,                      # an expected word was missed
                table[i][j - 1] + 1,                      # an extra word was added
                table[i - 1][j - 1] + (0 if same else 1), # match, or one word swapped
            )
    return table[-1][-1] / max(len(ref), 1)


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare Whisper models on speed and accuracy.")
    parser.add_argument("path", nargs="?", type=Path, default=DEFAULT_FILE, help="audio file to test with")
    parser.add_argument("--models", nargs="+", default=DEFAULT_MODELS, help="models to compare")
    parser.add_argument("--expected", help="the words actually spoken, to score accuracy")
    parser.add_argument("--runs", type=int, default=3, help="timed runs per model (default 3)")
    parser.add_argument("--beam-size", type=int, default=1, help="1 = fastest; 5 = more careful")
    parser.add_argument("--threads", type=int, default=0, help="processor threads (0 = library default)")
    parser.add_argument("--no-hint", action="store_true", help="don't tell Whisper the topic (clinic calls)")
    args = parser.parse_args()
    hint = None if args.no_hint else CLINIC_HINT

    expected = args.expected or KNOWN_TEXT.get(args.path.name)
    audio = decode_audio(str(args.path), sampling_rate=SAMPLE_RATE)
    print(f"File: {args.path.name} ({len(audio) / SAMPLE_RATE:.2f} s)")
    if expected:
        print(f'Expected: "{expected}"')
    print()

    results = []
    for name in args.models:
        print(f"--- {name} ---")
        ears = SpeechToText(name, hint=hint, cpu_threads=args.threads)
        # Warm-up run, not timed: the first run does one-time setup work
        # (like reserving memory), so timing it would be unfair.
        ears.transcribe(audio, beam_size=args.beam_size)
        runs = [ears.transcribe(audio, beam_size=args.beam_size) for _ in range(args.runs)]
        seconds = statistics.median(r.seconds_taken for r in runs)  # the middle value ignores one-off hiccups
        text = runs[0].text
        wer = word_error_rate(expected, text) if expected else None
        print(f'Heard: "{text}"\n')
        results.append((name, ears.load_seconds, seconds, seconds / runs[0].audio_seconds, wer))

    print(f"{'Model':<18}{'Load':>8}{'Transcribe':>12}{'Real-time':>11}{'Word errors':>13}")
    for name, load, seconds, rtf, wer in results:
        wer_text = f"{wer:.0%}" if wer is not None else "-"
        print(f"{name:<18}{load:>7.1f}s{seconds:>11.2f}s{rtf:>11.2f}{wer_text:>13}")
    print("\nReal-time = time taken / audio length (below 1.0 is faster than real time).")
    print("Load time is much longer the first time a model downloads.")


if __name__ == "__main__":
    main()
