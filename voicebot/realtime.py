"""
Real time (Stage 8): the voice bot as a live call from a web browser, built with Pipecat.

Pipecat is a framework for real-time voice apps. Everything is a stream of
FRAMES (small messages: a 20 ms piece of audio, a transcript, "the caller
started talking"...) passed along a PIPELINE of PROCESSORS:

  browser mic -> transport in -> VAD -> ears -> turns -> brain -> mouth -> latency -> transport out -> browser speaker
                               (Silero)        (whose turn)

All processors run at the same time (asyncio), so the bot keeps LISTENING while it
TALKS. That's what makes interruptions possible: when the caller talks over the bot,
the turn processor sends an InterruptionFrame through the pipeline, the mouth stops,
the transport drops its queued audio, and the browser throws away what it was about
to play.

Pipecat does the plumbing (audio transport, Silero VAD, turn-taking, interruptions).
Our own parts from Stages 2-7 plug in as processors: ears, brain with tools, mouth.
"""

import asyncio
import json
import time

import numpy as np
from fastapi import WebSocket
from openai import APIError
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.frames.frames import (
    BotStoppedSpeakingFrame,
    Frame,
    InputAudioRawFrame,
    InterruptionFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
    OutputAudioRawFrame,
    OutputTransportMessageFrame,
    OutputTransportMessageUrgentFrame,
    TranscriptionFrame,
    TTSAudioRawFrame,
    UserStartedSpeakingFrame,
    UserStoppedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.audio.vad_processor import VADProcessor
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.serializers.base_serializer import FrameSerializer
from pipecat.services.settings import STTSettings, TTSSettings
from pipecat.services.stt_service import SegmentedSTTService
from pipecat.services.tts_service import TTSService
from pipecat.transports.websocket.fastapi import FastAPIWebsocketParams, FastAPIWebsocketTransport
from pipecat.turns.user_stop.speech_timeout_user_turn_stop_strategy import SpeechTimeoutUserTurnStopStrategy
from pipecat.turns.user_turn_processor import UserTurnProcessor
from pipecat.turns.user_turn_strategies import UserTurnStrategies
from pipecat.utils.time import time_now_iso8601

from voicebot.audio import SAMPLE_RATE, resample
from voicebot.conversation import SORRY_TROUBLE
from voicebot.languages import for_the_brain, language_of
from voicebot.llm import Brain
from voicebot.stt import SpeechToText
from voicebot.tools import tool_event
from voicebot.tts import TextToSpeech


class BrowserSerializer(FrameSerializer):
    """
    Converts between WebSocket messages and Pipecat frames.

    Browser -> bot: binary messages are raw mic audio (16 kHz, 16-bit, mono).
    Bot -> browser: binary messages are audio to play (same format); text messages
    are JSON events for the page:
        {"type": "interrupt"}                       stop playing, drop queued audio
        {"type": "user" | "bot" | "tool", "text"}   words to show on screen
        {"type": "latency", "seconds": 1.9}         how long the caller waited
    """

    async def serialize(self, frame: Frame) -> list[str | bytes]:
        if isinstance(frame, OutputAudioRawFrame):
            return [frame.audio]
        if isinstance(frame, InterruptionFrame):
            return [json.dumps({"type": "interrupt"})]
        if isinstance(frame, (OutputTransportMessageFrame, OutputTransportMessageUrgentFrame)):
            return [json.dumps(frame.message)]
        return []  # every other frame stays inside the pipeline

    async def deserialize(self, data: str | bytes) -> list[Frame]:
        if isinstance(data, bytes):
            return [InputAudioRawFrame(audio=data, sample_rate=SAMPLE_RATE, num_channels=1)]
        return []


class LocalWhisperSTT(SegmentedSTTService):
    """
    Our ears as a Pipecat processor: the laptop's Whisper (Stage 2, English) or, since
    Stage 12, Whisper on Groq (cloud_stt.py: Hindi, English and Hinglish). Both have the
    same transcribe(audio, hint) method, so this class doesn't care which it gets.

    "Segmented" means Pipecat records while the VAD says the caller is talking, and
    hands us the whole piece when they pause. We transcribe it in a background
    thread, so the pipeline keeps running (and can still hear an interruption).
    """

    def __init__(self, ears: SpeechToText, hint: str | None = None, **kwargs):
        super().__init__(
            # How long transcribing usually takes at worst (base.en on this laptop: ~1-1.3 s).
            # The turn processor waits up to this long for the LAST piece's transcript
            # before ending the caller's turn. Left unset, it assumed "instant" and ended
            # a turn after "Hi, I'm John Doe", while the rest was still being transcribed.
            ttfs_p99_latency=2.0,
            # language=None: the cloud ears work out the language for every piece of speech.
            settings=STTSettings(model=ears.model_name, language=None),
            **kwargs,
        )
        self.ears = ears
        self.hint = hint  # words this call is likely to contain, like the doctors' names

    @property
    def wants_wav_segments(self) -> bool:
        return False  # we want raw 16-bit audio, not a WAV file

    @property
    def segment_sample_rate(self) -> int:
        return SAMPLE_RATE  # Whisper expects 16 kHz

    async def run_stt(self, audio: bytes):
        samples = np.frombuffer(audio, dtype=np.int16)
        result = await asyncio.to_thread(self.ears.transcribe, samples, self.hint)
        if result.text:
            # result= carries our Transcript along (with how long Whisper took) for the call page.
            yield TranscriptionFrame(result.text, user_id="caller", timestamp=time_now_iso8601(),
                                     finalized=True, result=result)


class LocalPiperTTS(TTSService):
    """
    Our mouth (Stage 3: Piper + speech_text cleanup + warm-up) as a Pipecat processor.

    Stage 12: it holds one voice per language. Pipecat hands us the reply one sentence
    at a time, and each sentence goes to the voice for its script (languages.language_of):
    any Devanagari -> the Hindi voice, otherwise the English voice. So a reply can start
    in English and carry on in Hindi.

    Pipecat cuts the brain's reply into sentences and calls run_tts for each. Piper
    is slow, blocking work, so each piece is made in a background thread; Pipecat's
    helper then converts it from Piper's 22,050/s to the call's 16,000/s and slices it
    into frames.
    """

    def __init__(self, mouths: dict[str, TextToSpeech], **kwargs):
        english = mouths["en"]
        super().__init__(settings=TTSSettings(model=None, voice=english.voice_name, language=None), **kwargs)
        self.mouths = mouths
        self.rate = english.sample_rate  # every voice's audio is converted to this rate

    async def run_tts(self, text: str, context_id: str):
        mouth = self.mouths.get(language_of(text), self.mouths["en"])

        async def pieces():
            sentences = iter(mouth.stream(text))
            while (sentence := await asyncio.to_thread(next, sentences, None)) is not None:
                samples = sentence.samples
                if mouth.sample_rate != self.rate:
                    samples = resample(samples, mouth.sample_rate, self.rate)
                yield samples.tobytes()

        async for frame in self._stream_audio_frames_from_iterator(
            pieces(), in_sample_rate=self.rate, context_id=context_id
        ):
            await self.stop_ttfb_metrics()
            yield frame


class BrainProcessor(FrameProcessor):
    """
    Our brain (Stage 7: tools, identity, confirmation rule) inside the pipeline.

    - Collects what the caller says during their turn (TranscriptionFrames).
    - When their turn ends, asks the brain IN A BACKGROUND THREAD, so the pipeline
      keeps listening. (The original project ran its LLM directly in the pipeline's
      loop, which froze listening while it waited for the network.)
    - Sends the reply on to the mouth, and shows it on the page.
    - Interruptions: a reply the caller never heard is dropped and removed from the
      history; a reply cut off mid-way is marked as interrupted, so the brain knows.
    """

    def __init__(self, brain: Brain, **kwargs):
        super().__init__(**kwargs)
        self.brain = brain
        self.heard: list[str] = []
        self.ears_seconds = 0.0           # Whisper time for this turn's LAST piece (for the page)
        self.ears_pieces = 0              # how many pieces Whisper heard this turn in
        self.ears_language = "en"         # what the last piece was in (Stage 12)
        self.ears_engine = ""             # which Whisper heard it
        self.turn = 0                     # goes up each time the caller starts talking
        self.turn_over = False            # has the current turn ended?
        self.replied_turn = -1            # the last turn we started a reply for
        self.busy = asyncio.Lock()        # one brain request at a time, in order
        self.speaking: int | None = None  # history position of the reply being spoken now

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)

        if isinstance(frame, TranscriptionFrame):
            self.heard.append(frame.text)
            # Whisper works on each piece as soon as the caller pauses, mostly WHILE they're
            # still talking. Only the last piece's time adds to their wait, so that's the one shown.
            self.ears_seconds = getattr(frame.result, "seconds_taken", 0.0)
            self.ears_pieces += 1
            self.ears_language = getattr(frame.result, "language", "en")
            self.ears_engine = getattr(frame.result, "engine", "")
            if self.turn_over:
                # Frames don't always arrive in the "obvious" order: the turn processor can
                # send "the caller stopped" just BEFORE the transcript that made it decide.
                # (The first version missed a whole turn because of this.)
                self._start_reply()
            return  # used here; the page is told separately in _reply
        if isinstance(frame, UserStartedSpeakingFrame):
            self.turn += 1
            self.turn_over = False
            await self.show({"type": "listening", "on": True})
        elif isinstance(frame, InterruptionFrame) and self.speaking is not None:
            self.brain.history[self.speaking]["content"] += " (The caller interrupted before I finished saying this.)"
            self.speaking = None
        elif isinstance(frame, BotStoppedSpeakingFrame):
            self.speaking = None
        elif isinstance(frame, UserStoppedSpeakingFrame):
            self.turn_over = True
            await self.show({"type": "listening", "on": False})
            self._start_reply()

        await self.push_frame(frame, direction)

    def _start_reply(self) -> None:
        """Reply once per turn, as soon as the turn has ended AND we have its words."""
        if self.replied_turn == self.turn or not self.heard:
            return
        said, self.heard = " ".join(self.heard).strip(), []
        ears = {"ears_ms": round(self.ears_seconds * 1000), "ears_pieces": self.ears_pieces,
                "language": self.ears_language, "engine": self.ears_engine}
        self.ears_seconds, self.ears_pieces = 0.0, 0
        self.replied_turn = self.turn
        self.create_task(self._reply(said, self.turn, ears), name="brain_reply")

    async def _reply(self, said: str, turn: int, ears: dict | None = None) -> None:
        await self.show({"type": "user", "text": said, **(ears or {})})
        loop = asyncio.get_running_loop()
        # The brain calls on_tool from its background thread; hop back to the pipeline's loop.
        self.brain.on_tool = lambda *call: asyncio.run_coroutine_threadsafe(self.show(tool_event(*call)), loop)

        async with self.busy:
            started = time.perf_counter()
            try:
                words = for_the_brain(said, (ears or {}).get("language", "en"))  # + "[spoken in Hindi]"
                reply = " ".join(await asyncio.to_thread(lambda: list(self.brain.stream_reply(words))))
            except APIError:
                reply = SORRY_TROUBLE
                self.brain.history.append({"role": "assistant", "content": reply})

        if turn != self.turn:
            # The caller started talking again before hearing this. Drop it, and take it
            # out of the history: they never heard it, so it was never "said".
            if self.brain.history and self.brain.history[-1] == {"role": "assistant", "content": reply}:
                self.brain.history.pop()
            return

        brain_ms = round((time.perf_counter() - started) * 1000)
        await self.show({"type": "bot", "text": reply, "model": self.brain.model_used, "brain_ms": brain_ms})
        self.speaking = len(self.brain.history) - 1
        await self.push_frame(LLMFullResponseStartFrame())
        await self.push_frame(LLMTextFrame(reply))
        await self.push_frame(LLMFullResponseEndFrame())

    async def show(self, message: dict) -> None:
        """Send an event to the call page (urgent: it doesn't wait behind audio)."""
        await self.push_frame(OutputTransportMessageUrgentFrame(message=message))


class LatencyMeter(FrameProcessor):
    """Measures the silence between the caller finishing and the bot starting, for the page."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.speech_ended: float | None = None
        self.waiting = False

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, VADUserStoppedSpeakingFrame):
            # The VAD only says "stopped" after stop_secs of quiet, so they really stopped earlier.
            self.speech_ended = time.perf_counter() - frame.stop_secs
        elif isinstance(frame, UserStartedSpeakingFrame):
            self.waiting = False
        elif isinstance(frame, UserStoppedSpeakingFrame):
            self.waiting = self.speech_ended is not None
        elif isinstance(frame, TTSAudioRawFrame) and self.waiting:
            self.waiting = False
            seconds = round(time.perf_counter() - self.speech_ended, 2)
            await self.push_frame(OutputTransportMessageUrgentFrame(message={"type": "latency", "seconds": seconds}))
        await self.push_frame(frame, direction)


def build_call(websocket: WebSocket, ears: SpeechToText, mouths: dict[str, TextToSpeech], brain: Brain,
               hint: str | None = None,
               turn_end_silence: float = 0.6) -> tuple[PipelineTask, FastAPIWebsocketTransport, BrainProcessor]:
    """
    Assemble one call's pipeline. Returns (task to run, transport, brain processor).
    mouths: one voice per language, {"en": ..., "hi": ...}. hint: words this call is likely to contain.
    """
    transport = FastAPIWebsocketTransport(
        websocket=websocket,
        params=FastAPIWebsocketParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            audio_in_sample_rate=SAMPLE_RATE,
            audio_out_sample_rate=SAMPLE_RATE,
            add_wav_header=False,
            serializer=BrowserSerializer(),
        ),
    )

    # Silero VAD: a small neural network that recognises human speech (not just
    # loudness, which coughs and clicks fooled in Stage 1). start_secs: speech must
    # last this long to count. stop_secs: this much quiet means "paused".
    vad = VADProcessor(vad_analyzer=SileroVADAnalyzer(params=VADParams(confidence=0.7, start_secs=0.2, stop_secs=0.2)))

    # Whose turn is it? A turn STARTS when the VAD hears speech, and that also
    # interrupts the bot if it's talking. A turn ENDS after `turn_end_silence`
    # seconds of quiet AND a transcript. The ears transcribe DURING that wait, so
    # the two overlap instead of adding up (in Stage 5 they happened one after the other).
    turns = UserTurnProcessor(user_turn_strategies=UserTurnStrategies(
        stop=[SpeechTimeoutUserTurnStopStrategy(user_speech_timeout=turn_end_silence)]))

    brain_processor = BrainProcessor(brain)
    pipeline = Pipeline([
        transport.input(),           # mic audio from the browser
        vad,                         # is someone speaking?
        LocalWhisperSTT(ears, hint), # ears
        turns,                       # whose turn is it? (and interruptions)
        brain_processor,             # brain + tools
        LocalPiperTTS(mouths),       # mouth
        LatencyMeter(),              # how long did the caller wait?
        transport.output(),          # audio and events back to the browser
    ])
    task = PipelineTask(
        pipeline,
        params=PipelineParams(audio_in_sample_rate=SAMPLE_RATE, audio_out_sample_rate=SAMPLE_RATE),
        idle_timeout_secs=300,  # end a call that's been silent for 5 minutes
        enable_rtvi=False,      # Pipecat's own client protocol; our page has its own simple events
    )
    return task, transport, brain_processor
