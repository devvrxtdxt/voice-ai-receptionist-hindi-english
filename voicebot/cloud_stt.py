"""
Cloud ears (Stage 12): Whisper large-v3-turbo on Groq, for Hindi, English and Hinglish.

Why the cloud? Our laptop ears (base.en) only know English, and a Whisper big enough
for good Hindi is far too slow on this CPU. Groq runs the largest Whisper on its own
chips. Measured: a 4-6 second sentence came back in 0.3-0.9 s, Hindi in Devanagari script.

The trade-offs, and what we do about them:
- Privacy: the caller's AUDIO now leaves the laptop (before, only the text went to
  the LLM). The server can be switched back to laptop-only ears: EARS=local.
- Free-plan limits: about 100 requests a day per Whisper model, and every pause in a
  sentence is a separate request. When one model is used up we try the next, and
  finally the laptop's English Whisper, so the bot never goes deaf.
- Whisper sometimes "hears" words in silence or noise (phrases it learned from video
  subtitles, like "Thanks for watching"). Those are thrown away.
"""

import io
import logging
import time
import wave

import numpy as np
from openai import APIConnectionError, APIStatusError, OpenAI

from voicebot.audio import SAMPLE_RATE
from voicebot.config import Settings
from voicebot.languages import ARABIC
from voicebot.stt import SpeechToText, Transcript

log = logging.getLogger(__name__)

CLOUD_MODELS = ("whisper-large-v3-turbo", "whisper-large-v3")  # first choice first
LANGUAGE_CODES = {"english": "en", "hindi": "hi", "urdu": "ur"}  # Groq names the language in full

# Things Whisper is known to invent in silence or noise. Compared in lower case, without spaces.
# A caller may really say "Thank you", so these are only dropped when Whisper ALSO doubts
# there was any speech (DOUBTFUL).
INVENTED = {"thankyou.", "thankyou", "thanksforwatching!", "thanksforwatching.", "you",
            "धन्यवाद।", "धन्यवाद", "सब्सक्राइबकरें", "सब्सक्राइबकरें।"}
DOUBTFUL = 0.2

SEEMS_SILENT = 0.6  # a segment Whisper itself thinks is probably not speech (no_speech_prob)...
UNSURE = -1.0       # ...AND whose words it isn't sure of (avg_logprob) is dropped


def speech_hint(doctor_names: list[str]) -> str:
    """
    Words the caller is likely to say, in both scripts. Whisper reads the hint as
    "earlier text": it fixed "Doctor Wong" being heard as "Dr. One Gone".
    """
    names = ", ".join(doctor_names)
    return (f"Riverside Clinic. Doctors: {names}. Appointment, book, cancel, reschedule, date of birth. "
            "नमस्ते, अपॉइंटमेंट, डॉक्टर, जन्मतिथि, सोमवार, मंगलवार, बुधवार, गुरुवार, शुक्रवार, शनिवार।")


def wav_bytes(samples: np.ndarray) -> bytes:
    """16-bit 16 kHz samples -> a WAV file in memory (the API wants a file)."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(samples.astype(np.int16).tobytes())
    return buffer.getvalue()


def _field(item, name, default=None):
    """Read a field whether the SDK gave us an object or a plain dict."""
    return item.get(name, default) if isinstance(item, dict) else getattr(item, name, default)


def keep_real_speech(segments: list) -> list[tuple[float, float, str]]:
    """Drop segments that are probably invented (see SEEMS_SILENT, UNSURE and INVENTED)."""
    kept = []
    for seg in segments:
        words = (_field(seg, "text") or "").strip()
        no_speech = _field(seg, "no_speech_prob", 0.0) or 0.0
        if not any(ch.isalpha() for ch in words):  # nothing but punctuation
            continue
        if no_speech > SEEMS_SILENT and (_field(seg, "avg_logprob", 0.0) or 0.0) < UNSURE:
            continue
        if words.lower().replace(" ", "") in INVENTED and no_speech > DOUBTFUL:
            continue
        kept.append((_field(seg, "start", 0.0), _field(seg, "end", 0.0), words))
    return kept


class CloudSpeechToText:
    """The same job as SpeechToText (transcribe audio into a Transcript), done on Groq."""

    def __init__(self, settings: Settings, fallback: SpeechToText | None = None,
                 models: tuple[str, ...] = CLOUD_MODELS, client=None):
        self.client = client or OpenAI(api_key=settings.api_key, base_url=settings.base_url,
                                       max_retries=0, timeout=10)
        self.models = models
        self.model_name = models[0]
        self.fallback = fallback  # the laptop's ears, used when every cloud model fails

    def transcribe(self, audio: np.ndarray, hint: str | None = None) -> Transcript:
        start = time.perf_counter()
        audio_seconds = len(audio) / SAMPLE_RATE
        file = wav_bytes(audio)
        for model in self.models:
            try:
                result = self._ask(model, file, hint)
                language = LANGUAGE_CODES.get(str(_field(result, "language", "")).lower(), "en")
                if language == "ur" or ARABIC.search(_field(result, "text", "")):
                    # Spoken Hindi and Urdu sound almost the same; Whisper sometimes picks Urdu
                    # and writes it in Arabic script, which our Hindi voice can't read. Ask again,
                    # this time saying it's Hindi.
                    result, language = self._ask(model, file, hint, language="hi"), "hi"
            except (APIStatusError, APIConnectionError) as error:  # used up, down, or unreachable
                log.warning("Cloud ears %s failed (%s), trying the next option", model, type(error).__name__)
                continue
            parts = keep_real_speech(_field(result, "segments", None) or [])
            text = " ".join(words for _, _, words in parts).strip()
            return Transcript(text, parts, audio_seconds, time.perf_counter() - start, language, model)

        if self.fallback is not None:  # never go deaf: English-only, but it works offline
            heard = self.fallback.transcribe(audio)
            heard.engine = f"{heard.engine} (laptop fallback)"
            return heard
        return Transcript("", [], audio_seconds, time.perf_counter() - start, "en", "none")

    def _ask(self, model: str, file: bytes, hint: str | None, language: str | None = None):
        options = {"language": language} if language else {}
        return self.client.audio.transcriptions.create(
            model=model, file=("speech.wav", file), response_format="verbose_json",
            temperature=0, prompt=hint or speech_hint([]), **options)
