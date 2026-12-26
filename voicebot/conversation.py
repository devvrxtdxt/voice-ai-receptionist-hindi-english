"""
The voice bot: ears + brain + mouth, taking turns with the caller.

One turn:
  1. listen   - wait until the caller has finished talking        (listener.py)
  2. hear     - turn their speech into text                        (stt.py)
  3. reply    - stream the brain's reply sentence by sentence into
                the mouth, and play each sentence as soon as it's
                ready                                              (llm.py, sentences.py, tts.py)

Step 3 is a pipeline, like an assembly line: while the caller hears sentence 1,
the brain is still writing sentence 2 and the mouth is making its audio.

What a caller notices is the SILENCE between when they stop talking and when
the bot starts. Every turn records when each step finished, so we can see
exactly where that silence comes from.
"""

import re
import time
from dataclasses import dataclass
from typing import Iterable, Iterator

from openai import APIError

from voicebot.audio import play_stream
from voicebot.listener import Listener, Utterance
from voicebot.llm import Brain
from voicebot.prompts import GREETING
from voicebot.sentences import SentenceSplitter
from voicebot.stt import SpeechToText
from voicebot.tts import TextToSpeech

GOODBYE = re.compile(r"\b(bye|goodbye|that's all|that is all)\b", re.IGNORECASE)
SORRY_TROUBLE = "Sorry, I'm having some trouble right now. Please call back in a few minutes."
SORRY_UNHEARD = "Sorry, I didn't catch that. Could you say it again?"


@dataclass
class TurnTimes:
    """When each step of a turn finished (time.perf_counter() values)."""

    speech_ended: float = 0.0    # the caller stopped talking
    listened: float = 0.0        # we were sure they'd finished
    heard: float = 0.0           # the ears turned it into text
    first_sentence: float = 0.0  # the brain finished its first sentence
    first_audio: float = 0.0     # the mouth finished that sentence's audio
    first_sound: float = 0.0     # the speakers started playing

    def report(self) -> str:
        steps = [
            ("waiting to be sure you'd finished", self.listened - self.speech_ended),
            ("ears: speech to text", self.heard - self.listened),
            ("brain: first sentence", self.first_sentence - self.heard),
            ("mouth: first audio", self.first_audio - self.first_sentence),
            ("speakers: start playing", self.first_sound - self.first_audio),
        ]
        lines = [f"    {name:<34}{seconds:5.2f} s" for name, seconds in steps]
        lines.append(f"    {'= silence after you stopped':<34}{self.first_sound - self.speech_ended:5.2f} s")
        return "\n".join(lines)


class VoiceBot:
    def __init__(self, ears: SpeechToText, brain: Brain, mouth: TextToSpeech, play: bool = True):
        self.ears, self.brain, self.mouth = ears, brain, mouth
        self.play = play  # False = make the audio but don't play it (for testing)

    def start_call(self) -> None:
        """
        A new caller: open a call session with the clinic system (if the brain has
        tools), start a fresh conversation with today's doctor list, and say hello.
        """
        if self.brain.tools:
            self.brain.tools.start_call()
        self.brain.reset()
        self.greet()

    def end_call(self) -> None:
        """Close the call session, so its token (and any verified identity) stops working."""
        if self.brain.tools:
            self.brain.tools.end_call()

    def greet(self) -> None:
        """Say hello first, like a real receptionist, and remember that we did."""
        self.brain.history.append({"role": "assistant", "content": GREETING})
        self._speak([GREETING], TurnTimes())

    def respond(self, utterance: Utterance) -> tuple[str, TurnTimes]:
        """One turn: hear what the caller said, then speak the brain's reply."""
        times = TurnTimes(speech_ended=utterance.speech_ended_at, listened=time.perf_counter())

        text = self.ears.transcribe(utterance.samples).text
        times.heard = time.perf_counter()
        print(f"You: {text or '(nothing)'}")

        if not text:
            self._speak([SORRY_UNHEARD], times)
            return text, times
        try:
            self._speak(self._brain_sentences(text), times)
        except APIError as error:
            # Every model failed. Say something rather than going silent, and record
            # that we said it. Any tool results from this turn stay in the history
            # (see Brain.resume), so if a booking went through, the brain still knows.
            print(f"  (the brain had a problem: {error})")
            self.brain.history.append({"role": "assistant", "content": SORRY_TROUBLE})
            self._speak([SORRY_TROUBLE], TurnTimes())
        return text, times

    def run(self, listener: Listener) -> None:
        """The whole call: greet, then take turns until the caller says goodbye."""
        self.start_call()
        try:
            while True:
                print("\n(listening...)")
                utterance = listener.listen()
                text, times = self.respond(utterance)
                print(times.report())
                if GOODBYE.search(text):
                    return
        finally:
            self.end_call()  # even if the call ends with Ctrl+C or an error

    def _brain_sentences(self, text: str) -> Iterator[str]:
        """The brain's reply, handed over one whole sentence at a time."""
        splitter = SentenceSplitter()
        for piece in self.brain.stream_reply(text):
            yield from splitter.feed(piece)
        if rest := splitter.flush():
            yield rest

    def _speak(self, sentences: Iterable[str], times: TurnTimes) -> None:
        """Turn sentences into audio and play it, recording when each step finished."""

        def audio() -> Iterator:
            # This runs in play_stream's "kitchen" thread, so the brain and mouth
            # keep working while the speakers play.
            for sentence in sentences:
                times.first_sentence = times.first_sentence or time.perf_counter()
                print(f"Bot: {sentence}")
                for spoken in self.mouth.stream(sentence):
                    times.first_audio = times.first_audio or time.perf_counter()
                    yield spoken.samples

        if self.play:
            start = time.perf_counter()
            times.first_sound = start + play_stream(audio(), self.mouth.sample_rate)
        else:
            for _ in audio():
                pass
            times.first_sound = times.first_audio
