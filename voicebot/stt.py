"""
The "ears": speech-to-text (STT) with faster-whisper.

Whisper is a speech recognition model from OpenAI, trained on about 680,000 hours
of audio. faster-whisper runs the same model through a faster engine
(CTranslate2), which makes it practical on a laptop processor.

Key rule: load the model ONCE and reuse it. Loading takes seconds, while
transcribing a short sentence should take well under a second. A voice bot that
reloaded the model for every sentence would feel broken.
"""

import os
import time
from dataclasses import dataclass

import numpy as np

# Hugging Face (where the models download from) warns on Windows that it can't
# use shortcuts ("symlinks") in its download folder. It's harmless; it just copies
# the files instead. This line hides that warning. It must run before the import.
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

from faster_whisper import WhisperModel  # noqa: E402

from voicebot.audio import to_float32  # noqa: E402

# Measured on this laptop (Ryzen 5 5600U), time per sentence:
#   tiny.en ~0.5 s, base.en ~1.0 s, distil-small.en ~2.9 s
# The original project uses distil-small.en, which is fast on a Mac but too slow
# here for a voice bot. base.en is the best balance of speed and accuracy.
DEFAULT_MODEL = "base.en"

# A short description of what callers talk about. Whisper reads it as "earlier
# text", which nudges it toward the right words: on a real recording it fixed
# "look an appointment" -> "book an appointment" for every model.
CLINIC_HINT = "A caller is phoning a medical clinic to book, reschedule or cancel an appointment."


@dataclass
class Transcript:
    """What the ears heard, plus how long it took."""

    text: str
    segments: list[tuple[float, float, str]]  # (start second, end second, words)
    audio_seconds: float                       # length of the audio
    seconds_taken: float                       # time spent transcribing
    language: str = "en"                       # "en" or "hi" (Stage 12)
    engine: str = ""                           # which model heard it, e.g. "base.en"

    @property
    def real_time_factor(self) -> float:
        """Time taken / audio length. Below 1.0 means faster than real time."""
        return self.seconds_taken / self.audio_seconds if self.audio_seconds else 0.0


class SpeechToText:
    def __init__(self, model_name: str = DEFAULT_MODEL, hint: str | None = CLINIC_HINT, cpu_threads: int = 0):
        """
        Load a Whisper model. The first time, it downloads (tens to hundreds of MB)
        into your user folder's .cache, and later runs reuse that copy.

        compute_type="int8" stores the model's numbers as 8-bit whole numbers
        instead of 32-bit decimals ("quantization"): 4x less memory and faster on
        a laptop processor, for a very small loss in accuracy.
        """
        self.model_name = model_name
        self.hint = hint
        start = time.perf_counter()
        self.model = WhisperModel(model_name, device="cpu", compute_type="int8", cpu_threads=cpu_threads)
        self.load_seconds = time.perf_counter() - start

    def transcribe(self, audio: np.ndarray, hint: str | None = None, beam_size: int = 1) -> Transcript:
        """
        Turn 16 kHz mono audio into text.

        Whisper always works on a 30-second window (short audio gets padded with
        silence), so a 2-second sentence takes about as long as a 6-second one.

        beam_size=1 ("greedy") picks the single most likely next word each time:
        the fastest option. Higher values keep several candidate sentences going
        and pick the best one at the end, which is slower and sometimes a bit more
        accurate.

        hint: a topic hint for this call (for example with the doctors' names), used
        instead of the default one. The same interface as the cloud ears (cloud_stt.py).
        """
        if audio.dtype == np.int16:
            audio = to_float32(audio)

        start = time.perf_counter()
        segments, info = self.model.transcribe(
            audio,
            language="en",                    # skip guessing the language
            beam_size=beam_size,
            condition_on_previous_text=False, # don't let one mistake carry into the next sentence
            initial_prompt=hint or self.hint, # the topic hint (None = no hint)
        )
        # `segments` is a generator: nothing has been transcribed yet. The real
        # work happens while this loop pulls the segments out one by one.
        parts = [(seg.start, seg.end, seg.text.strip()) for seg in segments]
        seconds_taken = time.perf_counter() - start

        text = " ".join(words for _, _, words in parts).strip()
        return Transcript(text, parts, info.duration, seconds_taken, language="en", engine=self.model_name)
