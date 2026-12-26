r"""
Stage 1, script 1: record your voice, save it as a WAV file, and play it back.

How to run (from the My-Project folder):
    .venv\Scripts\python labs\01_audio\record.py                # record 5 seconds
    .venv\Scripts\python labs\01_audio\record.py --seconds 3    # record 3 seconds
    .venv\Scripts\python labs\01_audio\record.py --list-devices # show your mics and speakers

The big idea: a microphone measures air pressure thousands of times per second.
Each measurement is one number, called a "sample". Digital audio is just a long
list of those numbers.
"""

import argparse
import wave
from pathlib import Path

import numpy as np
import sounddevice as sd

# ---- The three settings that describe digital audio -------------------------
SAMPLE_RATE = 16_000  # samples per second (16 kHz). The standard for speech AI:
                      # Whisper (our "ears") and Silero VAD both expect it.
CHANNELS = 1          # 1 = mono, one microphone. Speech AI doesn't need stereo.
SAMPLE_WIDTH = 2      # bytes per sample. 2 bytes = 16 bits, so every sample is a
                      # whole number from -32768 to 32767. This format is called
                      # "16-bit PCM", and it's what the real project streams around.
MAX_VALUE = 32767     # the loudest value a 16-bit sample can hold
WARMUP_SECONDS = 1.0  # many laptop mics send pure silence for about a second after
                      # switching on, so we record that part and throw it away

RECORDINGS_DIR = Path(__file__).parent / "recordings"


def list_devices() -> None:
    """Show every microphone and speaker that Windows offers."""
    print(sd.query_devices())
    print("\nIn the list above, '>' marks your default microphone and '<' your default speaker.")
    print("To use a different microphone, pick a line that says 'in' and pass its number, e.g. --device 1")


def record(seconds: float, device: int | None) -> np.ndarray:
    """Record from the microphone and return the samples as a 1-D list of numbers."""
    num_samples = int(seconds * SAMPLE_RATE)
    # A "stream" is a non-stop flow of audio from the mic. The live voice bot in
    # Stage 8 works the same way, just in small chunks instead of one big read.
    with sd.InputStream(samplerate=SAMPLE_RATE, channels=CHANNELS, dtype="int16", device=device) as stream:
        print("Switching on the microphone...")
        stream.read(int(WARMUP_SECONDS * SAMPLE_RATE))  # let the mic wake up; ignore this part
        print(f"Recording {seconds:g} seconds... speak now!")
        # read() waits until it has collected all the samples we asked for.
        audio, overflowed = stream.read(num_samples)
    print("Done recording.\n")
    if overflowed:
        print("Warning: the computer was too busy and a little audio was lost.\n")
    # read() returns a table shaped (samples, channels). We have one channel,
    # so we take that single column.
    return audio[:, 0]


def save_wav(samples: np.ndarray, path: Path) -> None:
    """Save samples as a WAV file: a small header describing the audio, then the raw numbers."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wav_file:
        # The header: these three facts are what a player needs to read the numbers back.
        wav_file.setnchannels(CHANNELS)
        wav_file.setsampwidth(SAMPLE_WIDTH)
        wav_file.setframerate(SAMPLE_RATE)
        # The body: the numbers turned into raw bytes (2 bytes per sample).
        wav_file.writeframes(samples.tobytes())


def describe(samples: np.ndarray) -> None:
    """Print simple facts about the recording."""
    # Switch to decimal numbers first. Squaring a 16-bit number like 30000
    # overflows a 16-bit box, so we need a bigger type for the math.
    as_float = samples.astype(np.float64)
    duration = len(samples) / SAMPLE_RATE
    peak = np.abs(as_float).max()
    rms = np.sqrt(np.mean(as_float**2))  # "root mean square": the average loudness

    print(f"Samples recorded : {len(samples):,}  ({SAMPLE_RATE:,} per second x {duration:g} s)")
    print(f"Size in memory   : {samples.nbytes:,} bytes  ({SAMPLE_WIDTH} bytes per sample)")
    print(f"First 10 samples : {samples[:10].tolist()}")
    print(f"Loudest sample   : {peak:,.0f} of {MAX_VALUE:,}  ({peak / MAX_VALUE:.0%} of the maximum)")
    print(f"Average loudness : {rms:,.0f}  (RMS)")

    if peak < 0.02 * MAX_VALUE:
        print(
            "\nWarning: this is nearly silent. Check that your mic isn't muted, that Windows"
            "\nallows desktop apps to use the microphone (Settings > Privacy > Microphone),"
            "\nand that the right mic is chosen (run with --list-devices)."
        )
    elif peak >= MAX_VALUE:
        print(
            "\nWarning: the sound hit the maximum value (\"clipping\"), so it may sound"
            "\ndistorted. Try speaking a little further from the mic."
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Record your voice, save it, and play it back.")
    parser.add_argument("--seconds", type=float, default=5, help="how long to record (default 5)")
    parser.add_argument("--name", default="my_voice", help="file name, without .wav (default my_voice)")
    parser.add_argument("--device", type=int, default=None, help="microphone number from --list-devices")
    parser.add_argument("--no-play", action="store_true", help="don't play the recording back")
    parser.add_argument("--list-devices", action="store_true", help="list microphones and speakers, then stop")
    args = parser.parse_args()

    if args.list_devices:
        list_devices()
        return

    samples = record(args.seconds, args.device)
    describe(samples)

    path = RECORDINGS_DIR / f"{args.name}.wav"
    save_wav(samples, path)
    print(f"\nSaved to {path}  ({path.stat().st_size:,} bytes on disk)")

    if not args.no_play:
        print("Playing it back...")
        sd.play(samples, SAMPLE_RATE)
        sd.wait()
        print("Done.")


if __name__ == "__main__":
    main()
