"""
Audio helpers shared by the whole project.

These are the tested pieces of Stage 1 (labs/01_audio/record.py), moved here so
every later stage can reuse them instead of copying them.
"""

import queue
import threading
import time
import wave
from pathlib import Path
from typing import Iterable

import numpy as np

SAMPLE_RATE = 16_000  # samples per second; what Whisper and Silero VAD expect
CHANNELS = 1          # mono
SAMPLE_WIDTH = 2      # bytes per sample (16-bit PCM)
FULL_SCALE = 32768    # 16-bit samples run from -32768 to 32767
WARMUP_SECONDS = 1.0  # this laptop's mic sends ~1 s of pure silence after switching on


def sound_card():
    """
    The microphone/speaker library, loaded only when something actually records or plays.
    The servers never do (in Stage 8 the browser owns the mic), and a server or Docker
    container has no sound card at all, so importing it at the top would crash them.
    """
    try:
        import sounddevice
    except (ImportError, OSError) as error:
        raise RuntimeError('No sound support here. On your laptop: pip install -e ".[mic]"') from error
    return sounddevice


def record(seconds: float, device: int | None = None) -> np.ndarray:
    """Record from the microphone. Returns 16-bit samples (whole numbers)."""
    sd = sound_card()
    with sd.InputStream(samplerate=SAMPLE_RATE, channels=CHANNELS, dtype="int16", device=device) as stream:
        stream.read(int(WARMUP_SECONDS * SAMPLE_RATE))  # let the mic wake up; ignore this part
        print(f"Recording {seconds:g} seconds... speak now!")
        audio, _overflowed = stream.read(int(seconds * SAMPLE_RATE))
    print("Done recording.")
    return audio[:, 0]


def save_wav(samples: np.ndarray, path: Path, sample_rate: int = SAMPLE_RATE) -> None:
    """Save 16-bit samples as a WAV file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wav_file:
        wav_file.setnchannels(CHANNELS)
        wav_file.setsampwidth(SAMPLE_WIDTH)
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(samples.astype(np.int16).tobytes())


def play(samples: np.ndarray, sample_rate: int) -> None:
    """Play samples through the speakers and wait until they finish."""
    sd = sound_card()
    sd.play(samples, sample_rate)
    sd.wait()


def play_stream(pieces: Iterable[np.ndarray], sample_rate: int) -> float:
    """
    Play audio pieces as soon as each one is ready, while the next one is still
    being made. Returns how many seconds passed before the first sound.

    Two workers share the job, like a kitchen and a waiter:
    - a background thread (the kitchen) makes the pieces and puts them in a queue;
    - this thread (the waiter) takes each piece from the queue and plays it.
    Without the second worker, the speakers would sit silent while each next
    piece was being made, leaving gaps between sentences.
    """
    sd = sound_card()
    ready: queue.Queue = queue.Queue()
    problems: list[BaseException] = []

    def kitchen() -> None:
        try:
            for piece in pieces:
                ready.put(piece)
        except BaseException as error:  # e.g. the brain's internet request failed
            problems.append(error)
        finally:
            # ALWAYS send the "that's everything" signal. If the kitchen crashed
            # without it, the waiter below would wait forever and the bot would freeze.
            ready.put(None)

    start = time.perf_counter()
    threading.Thread(target=kitchen, daemon=True).start()

    first_sound = 0.0
    with sd.OutputStream(samplerate=sample_rate, channels=CHANNELS, dtype="int16") as speaker:
        while (piece := ready.get()) is not None:  # wait for the next piece
            if not first_sound:
                first_sound = time.perf_counter() - start
            speaker.write(piece)  # returns once the speaker has room for more
    if problems:
        raise problems[0]  # hand the kitchen's error to whoever called us
    return first_sound


def loudness_db(samples: np.ndarray) -> float:
    """
    Average loudness in decibels (Stage 1): 0 dB is the loudest possible,
    about -60 dB is a quiet room. Perfect silence is floored at -90 dB.
    """
    rms = np.sqrt(np.mean(samples.astype(np.float64) ** 2)) if len(samples) else 0.0
    return max(20 * np.log10(rms / FULL_SCALE + 1e-12), -90.0)


def resample(samples: np.ndarray, from_rate: int, to_rate: int) -> np.ndarray:
    """
    Change the sample rate, e.g. the mouth's 22,050/s to the ears' 16,000/s.

    The sound stays the same length; we measure it at new moments in time. Each
    new sample is drawn on a straight line between its two nearest old samples
    ("linear interpolation"). It's simple and fine for speech; music tools use
    fancier filters.
    """
    if from_rate == to_rate:
        return samples
    duration = len(samples) / from_rate
    old_times = np.arange(len(samples)) / from_rate
    new_times = np.arange(int(duration * to_rate)) / to_rate
    return np.interp(new_times, old_times, samples.astype(np.float32)).astype(samples.dtype)


def to_float32(samples: np.ndarray) -> np.ndarray:
    """
    Convert 16-bit whole numbers to decimals between -1 and 1.

    AI models work with decimals, so this is the format Whisper wants.
    It's the same sound, just measured on a different scale.
    """
    return samples.astype(np.float32) / FULL_SCALE
