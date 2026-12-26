r"""
Stage 1, script 2: look inside a WAV file.

It shows the WAV header, the raw numbers, and a loudness chart over time.
Then it finds where you were speaking, using the simplest possible
"voice activity detector" (VAD): loud means speech, quiet means silence.

How to run (from the My-Project folder):
    .venv\Scripts\python labs\01_audio\inspect_audio.py                 # inspects recordings\my_voice.wav
    .venv\Scripts\python labs\01_audio\inspect_audio.py some\other.wav
    .venv\Scripts\python labs\01_audio\inspect_audio.py --margin 10     # make it more sensitive
"""

import argparse
import wave
from pathlib import Path

import numpy as np

CHUNK_MS = 20       # we judge the audio in 20 ms slices. Real-time voice systems work
                    # in 10-30 ms chunks; the original project uses 20 ms (640 bytes).
ROW_MS = 100        # one row of the chart = 100 ms, so 5 seconds fits on screen
FULL_SCALE = 32768  # the largest size a 16-bit sample can have
QUIETEST_DB = -90.0 # floor for the math, so perfect silence doesn't become "minus infinity"
DIGITAL_SILENCE_DB = -80.0  # even a silent room through a mic is louder than this, so
                            # anything quieter means "no sound arrived at all"
CHART_MIN_DB = -70.0
CHART_WIDTH = 50

DEFAULT_FILE = Path(__file__).parent / "recordings" / "my_voice.wav"


def read_wav(path: Path) -> tuple[np.ndarray, int]:
    """Read a 16-bit WAV file. Returns (samples, sample_rate)."""
    with wave.open(str(path), "rb") as wav_file:
        channels = wav_file.getnchannels()
        sample_width = wav_file.getsampwidth()
        sample_rate = wav_file.getframerate()
        num_samples = wav_file.getnframes()
        raw_bytes = wav_file.readframes(num_samples)

    file_size = path.stat().st_size
    print("== The header (the description at the start of the file) ==")
    print(f"Channels       : {channels}")
    print(f"Bits per sample: {sample_width * 8}")
    print(f"Sample rate    : {sample_rate:,} per second")
    print(f"Duration       : {num_samples / sample_rate:.2f} s")
    print(f"File size      : {file_size:,} bytes = {file_size - len(raw_bytes)} header bytes"
          f" + {len(raw_bytes):,} audio bytes")

    if sample_width != 2:
        raise SystemExit(f"This script only reads 16-bit WAV files (this one is {sample_width * 8}-bit).")

    # Turn the raw bytes back into numbers: every 2 bytes become one 16-bit sample.
    samples = np.frombuffer(raw_bytes, dtype=np.int16)
    if channels > 1:
        # Stereo files alternate left, right, left, right... Keep just the first channel.
        samples = samples.reshape(-1, channels)[:, 0]
    return samples, sample_rate


def loudness_per_chunk(samples: np.ndarray, sample_rate: int) -> np.ndarray:
    """Split the audio into 20 ms chunks and measure each chunk's loudness in decibels."""
    chunk_size = sample_rate * CHUNK_MS // 1000  # 320 samples at 16 kHz
    num_chunks = len(samples) // chunk_size       # a few leftover samples at the end are skipped
    chunks = samples[: num_chunks * chunk_size].reshape(num_chunks, chunk_size).astype(np.float64)

    print(f"\n== Chunks ==\nEach {CHUNK_MS} ms chunk = {chunk_size} samples = {chunk_size * 2} bytes."
          f" This file has {num_chunks} chunks.")

    rms = np.sqrt((chunks**2).mean(axis=1))  # average loudness of each chunk
    # Decibels "relative to full scale" (dBFS): 0 dB is the loudest the file can hold,
    # every -6 dB is about half as loud, and -60 dB is very quiet.
    db = 20 * np.log10(rms / FULL_SCALE + 1e-12)
    return np.maximum(db, QUIETEST_DB)


def find_speech(is_speech: np.ndarray, max_gap_chunks: int) -> list[tuple[int, int]]:
    """
    Group loud chunks into speech segments, as (first_chunk, end_chunk) pairs.

    Short pauses between words shouldn't end a segment, so a segment only ends
    after more than `max_gap_chunks` quiet chunks in a row. This is the same idea
    as Silero VAD's "stop_secs" setting in the original project.
    """
    segments = []
    start = None
    quiet_run = 0
    for i, loud in enumerate(is_speech):
        if loud:
            if start is None:
                start = i  # speech begins
            quiet_run = 0
        elif start is not None:
            quiet_run += 1
            if quiet_run > max_gap_chunks:  # quiet for long enough: speech has ended
                segments.append((start, i - quiet_run + 1))
                start, quiet_run = None, 0
    if start is not None:  # still speaking when the file ended
        segments.append((start, len(is_speech) - quiet_run))
    return segments


def draw_chart(db: np.ndarray, is_speech: np.ndarray, threshold: float) -> None:
    """Print one row per 100 ms: a bar for how loud it was, and a note if it was speech."""
    chunks_per_row = ROW_MS // CHUNK_MS
    print(f"\n== Loudness over time (one row = {ROW_MS} ms, '#' = louder, '|' = speech line) ==")
    threshold_col = int((threshold - CHART_MIN_DB) / -CHART_MIN_DB * CHART_WIDTH)
    for row_start in range(0, len(db), chunks_per_row):
        row_db = db[row_start : row_start + chunks_per_row].max()
        row_speech = is_speech[row_start : row_start + chunks_per_row].any()
        bar_len = int(np.clip((row_db - CHART_MIN_DB) / -CHART_MIN_DB, 0, 1) * CHART_WIDTH)
        bar = list("#" * bar_len + " " * (CHART_WIDTH - bar_len))
        if 0 <= threshold_col < CHART_WIDTH and bar[threshold_col] == " ":
            bar[threshold_col] = "|"
        seconds = row_start * CHUNK_MS / 1000
        note = "  speech" if row_speech else ""
        print(f"{seconds:5.1f}s {''.join(bar)} {row_db:6.1f} dB{note}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Look inside a WAV file and find the speech.")
    parser.add_argument("path", nargs="?", type=Path, default=DEFAULT_FILE, help="WAV file to inspect")
    parser.add_argument("--margin", type=float, default=15,
                        help="how many dB above the background noise counts as speech (default 15)")
    parser.add_argument("--gap-ms", type=int, default=200,
                        help="pauses shorter than this don't end a speech segment (default 200)")
    args = parser.parse_args()

    if not args.path.exists():
        raise SystemExit(f"File not found: {args.path}\nRecord one first with labs\\01_audio\\record.py")

    samples, sample_rate = read_wav(args.path)
    print(f"First 10 samples: {samples[:10].tolist()}")

    db = loudness_per_chunk(samples, sample_rate)
    if len(db) == 0:
        raise SystemExit("This file is shorter than one chunk, so there's nothing to measure.")

    # Guess the background noise from the quietest 10% of chunks, then call a chunk
    # "speech" if it's clearly louder than that. Adapting to the room like this works
    # better than one fixed number, because every mic and room is different.
    #
    # Skip chunks of digital silence first. They aren't room noise: usually the mic
    # hadn't switched on yet. Counting them drags the guess far too low, and then
    # ordinary room noise gets mistaken for speech.
    has_sound = db > DIGITAL_SILENCE_DB
    if not has_sound.all():
        print(f"Skipped {np.count_nonzero(~has_sound)} chunks of digital silence"
              " (no sound arrived at all, e.g. the mic was still switching on).")
    noise_floor = np.percentile(db[has_sound], 10) if has_sound.any() else QUIETEST_DB
    threshold = noise_floor + args.margin
    is_speech = db > threshold
    print(f"Background noise is about {noise_floor:.1f} dB, so anything above"
          f" {threshold:.1f} dB counts as speech.")

    draw_chart(db, is_speech, threshold)

    segments = find_speech(is_speech, max_gap_chunks=args.gap_ms // CHUNK_MS)
    print("\n== Speech found ==")
    if not segments:
        print("None. Try speaking louder, or lower --margin.")
    speech_seconds = 0.0
    for start, end in segments:
        start_s, end_s = start * CHUNK_MS / 1000, end * CHUNK_MS / 1000
        speech_seconds += end_s - start_s
        print(f"{start_s:5.2f}s -> {end_s:5.2f}s  ({end_s - start_s:.2f} s)")
    total = len(db) * CHUNK_MS / 1000
    print(f"Speech: {speech_seconds:.2f} s out of {total:.2f} s.")


if __name__ == "__main__":
    main()
