"""
The "mouth": text-to-speech (TTS) with Piper.

How Piper speaks:
1. espeak-ng (a pronunciation library built into Piper) turns spelling into
   phonemes, the sounds of speech: "book" -> b ʊ k. It also splits the text
   into sentences.
2. A neural network (a VITS model, stored as an .onnx file) turns each
   sentence's phonemes straight into audio samples.
3. The audio comes out one sentence at a time, so the bot can start talking
   before it has made the whole reply.
"""

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

import numpy as np
from piper_tts import PiperVoice, SynthesisConfig
from piper_tts.download_voices import download_voice

from voicebot.speech_text import prepare_for_speech

DEFAULT_VOICE = "en_US-lessac-medium"  # the original project's voice: US English, medium quality
HINDI_VOICE = "hi_IN-priyamvada-medium"  # Stage 12: a female Hindi voice, to match
VOICES_DIR = Path.home() / ".cache" / "piper-voices"  # outside OneDrive, next to the Whisper models


def voice_file(name: str) -> Path:
    """Find a voice's .onnx file, downloading it (around 60 MB) the first time."""
    path = VOICES_DIR / f"{name}.onnx"
    if not path.exists():
        print(f"Downloading the '{name}' voice...")
        VOICES_DIR.mkdir(parents=True, exist_ok=True)
        download_voice(name, VOICES_DIR)
    return path


@dataclass
class Sentence:
    """One spoken sentence."""

    samples: np.ndarray  # 16-bit audio
    phonemes: str        # the speech sounds Piper used
    ready_after: float   # seconds from the start until this sentence's audio was ready


class TextToSpeech:
    def __init__(self, voice: str = DEFAULT_VOICE, speed: float = 1.0):
        """
        Load a Piper voice once and reuse it (same rule as the ears).

        speed: 1.0 is normal, 1.2 is 20% faster. Piper calls this "length_scale",
        which works the other way around: a bigger length means slower speech.
        """
        self.voice_name = voice
        self.language = voice.split("_")[0]  # "en_US-lessac-medium" -> "en", "hi_IN-..." -> "hi"
        start = time.perf_counter()
        self.voice = PiperVoice.load(voice_file(voice))
        self.sample_rate = self.voice.config.sample_rate  # 22,050 for this voice
        self.config = SynthesisConfig(length_scale=1.0 / speed)
        # Warm up: the very first sentence takes ~4 s on this laptop because of
        # one-time setup, then each sentence takes a fraction of a second. Doing
        # it now, at startup, means the first caller doesn't wait for it.
        self.speak("Hello.")
        self.load_seconds = time.perf_counter() - start

    def stream(self, text: str, clean: bool = True) -> Iterator[Sentence]:
        """
        Yield the audio one sentence at a time, as soon as each is ready.

        clean=True first fixes text that reads badly out loud (markdown, emoji,
        computer dates...); see speech_text.py.
        """
        start = time.perf_counter()
        if clean:
            text = prepare_for_speech(text, self.language)
        for chunk in self.voice.synthesize(text, self.config):
            yield Sentence(
                samples=chunk.audio_int16_array,
                phonemes="".join(chunk.phonemes),
                ready_after=time.perf_counter() - start,
            )

    def speak(self, text: str, clean: bool = True) -> np.ndarray:
        """Make the whole reply at once. Simpler, but nothing plays until it's all done."""
        pieces = [sentence.samples for sentence in self.stream(text, clean)]
        return np.concatenate(pieces) if pieces else np.zeros(0, dtype=np.int16)
