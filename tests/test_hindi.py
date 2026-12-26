"""
Hindi and Hinglish (Stage 12): the cloud ears, choosing a voice, text cleanup and the prompt.

The cloud ears are tested with a pretend Groq client, so these tests are fast, free, and
can act out things that are hard to make happen for real: a used-up free plan, Whisper
choosing Urdu, invented words in silence.
"""

from types import SimpleNamespace

import httpx
import numpy as np
import openai

from voicebot.cloud_stt import CloudSpeechToText, keep_real_speech, speech_hint
from voicebot.config import Settings
from voicebot.languages import for_the_brain, language_of
from voicebot.prompts import BILINGUAL_GREETING, system_prompt
from voicebot.speech_text import prepare_for_speech
from voicebot.stt import Transcript

SETTINGS = Settings(api_key="test", base_url="http://test", models=("test",))
ONE_SECOND = np.zeros(16000, np.int16)


def answer(text: str, language: str = "Hindi", no_speech: float = 0.01, logprob: float = -0.2) -> dict:
    """What Groq sends back (verbose_json), for one segment of speech."""
    return {"text": text, "language": language,
            "segments": [{"text": text, "start": 0.0, "end": 1.0, "no_speech_prob": no_speech, "avg_logprob": logprob}]}


def used_up() -> openai.RateLimitError:
    response = httpx.Response(429, request=httpx.Request("POST", "http://test"))
    return openai.RateLimitError("Rate limit reached: requests per day", response=response, body=None)


class PretendGroq:
    """Answers transcription requests from a list, and remembers what it was asked."""

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []
        self.audio = SimpleNamespace(transcriptions=self)

    def create(self, **request):
        self.asked.append(request)
        reply = self.answers.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


class LaptopEars:
    def transcribe(self, audio, hint=None):
        return Transcript("hello", [], 1.0, 1.0, "en", "base.en")


# ---- The cloud ears ----

def test_hindi_comes_back_with_its_language_and_engine():
    groq = PretendGroq(answer("मुझे सोमवार को डॉक्टर मेहता से मिलना है।"))
    heard = CloudSpeechToText(SETTINGS, client=groq).transcribe(ONE_SECOND, hint=speech_hint(["Dr. Rahul Mehta"]))
    assert heard.text == "मुझे सोमवार को डॉक्टर मेहता से मिलना है।"
    assert (heard.language, heard.engine) == ("hi", "whisper-large-v3-turbo")
    assert "Dr. Rahul Mehta" in groq.asked[0]["prompt"]  # the hint went along with the audio


def test_hindi_written_in_urdu_script_is_asked_again_as_hindi():
    groq = PretendGroq(answer("مجھے سوموار کو", language="Urdu"), answer("मुझे सोमवार को"))
    heard = CloudSpeechToText(SETTINGS, client=groq).transcribe(ONE_SECOND)
    assert heard.text == "मुझे सोमवार को" and heard.language == "hi"
    assert groq.asked[1]["language"] == "hi"


def test_a_used_up_model_falls_back_to_the_next_then_to_the_laptop():
    groq = PretendGroq(used_up(), answer("Hello", language="English"))
    heard = CloudSpeechToText(SETTINGS, client=groq).transcribe(ONE_SECOND)
    assert heard.engine == "whisper-large-v3" and heard.language == "en"

    groq = PretendGroq(used_up(), used_up())
    heard = CloudSpeechToText(SETTINGS, client=groq, fallback=LaptopEars()).transcribe(ONE_SECOND)
    assert heard.text == "hello" and heard.engine == "base.en (laptop fallback)"  # never deaf


def test_invented_words_are_dropped_but_a_real_thank_you_is_kept():
    def kept(text, no_speech, logprob=-0.2):
        return keep_real_speech(answer(text, no_speech=no_speech, logprob=logprob)["segments"])

    assert kept("Thank you.", no_speech=0.5) == []        # a classic invention in near-silence
    assert kept("Thank you.", no_speech=0.01) != []       # a caller really saying it
    assert kept("Book me in.", no_speech=0.9, logprob=-1.5) == []  # Whisper doubts it was speech
    assert kept("...", no_speech=0.0) == []               # no words at all


# ---- Choosing the voice, and cleaning text for it ----

def test_each_sentence_goes_to_the_voice_for_its_script():
    assert language_of("सोमवार को सुबह 11 बजे।") == "hi"
    assert language_of("डॉक्टर Mehta के साथ।") == "hi"  # the Hindi voice reads the English name itself
    assert language_of("Monday at 11 AM.") == "en"
    assert language_of("Kya aapko theek lagega?") == "en"  # Hindi in English letters: why the prompt forbids it


def test_hindi_text_skips_the_english_only_cleanup():
    assert prepare_for_speech("सोमवार 14:00 बजे, Dr. Mehta", "hi") == "सोमवार 14:00 बजे, Dr. Mehta"
    assert prepare_for_speech("Monday at 14:00 with Dr. Mehta") == "Monday at 2 PM with Doctor Mehta"
    assert prepare_for_speech("कल मिलते हैं 👋 ।", "hi") == "कल मिलते हैं।"  # emoji still go


# ---- The brain's instructions ----

def test_the_prompt_asks_for_devanagari_and_english_tool_details():
    prompt = system_prompt(doctors=[{"id": 1, "name": "Dr. Rahul Mehta", "specialty": "General Practice",
                                     "working_days": ["Monday"], "hours": "9:00 AM to 5:00 PM"}])
    assert "Devanagari" in prompt and "Priya Sharma" in prompt  # reply in Devanagari; tools in English letters
    assert language_of(BILINGUAL_GREETING) == "hi" and "How can I help" in BILINGUAL_GREETING


def test_each_turn_tells_the_brain_which_language_it_was_spoken_in():
    assert for_the_brain("Which days does Dr. Wong work?", "en") == "Which days does Dr. Wong work? [spoken in English]"
    assert for_the_brain("नमस्ते", "hi") == "नमस्ते [spoken in Hindi]"
