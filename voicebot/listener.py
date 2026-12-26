"""
Listening: knowing when the caller starts and stops talking ("endpointing").

A phone bot can't ask "press Enter when you're done". It has to decide on its
own when you've finished, using Stage 1's idea: loud chunks are speech, quiet
chunks are silence, compared against the room's background noise.

The hard trade-off is how long a silence means "finished":
- too short, and the bot jumps in while you pause to think mid-sentence;
- too long, and every reply starts with an awkward wait.
People pause for about 0.2-0.5 s between words, so we wait 0.7 s by default.

Two parts, kept apart on purpose:
- Endpointer: the decision logic. It just takes chunks and their loudness, so it
  can be tested with made-up numbers, no microphone needed (tests/test_listener.py).
- Listener: connects the Endpointer to the real microphone.
"""

import time
from collections import deque
from dataclasses import dataclass, field

import numpy as np

from voicebot.audio import SAMPLE_RATE, WARMUP_SECONDS, loudness_db, sound_card

CHUNK_MS = 20
CHUNK_SAMPLES = SAMPLE_RATE * CHUNK_MS // 1000  # 320 samples


def chunks_for(seconds: float) -> int:
    """How many 20 ms chunks fit in this many seconds."""
    return max(1, round(seconds * 1000 / CHUNK_MS))


@dataclass
class Endpointer:
    threshold_db: float              # louder than this = speech
    start_seconds: float = 0.06      # this much loud audio in a row = you started (ignores clicks)
    end_seconds: float = 0.7         # this much quiet in a row = you finished
    pre_roll_seconds: float = 0.3    # keep this much audio from just BEFORE you started
    max_seconds: float = 15.0        # stop listening after this long, whatever happens

    started: bool = field(default=False, init=False)
    loud_run: int = field(default=0, init=False)
    quiet_run: int = field(default=0, init=False)
    chunks: list = field(default_factory=list, init=False)

    def __post_init__(self) -> None:
        # The pre-roll is a "rolling" buffer: it keeps only the latest few chunks.
        # Speech detection needs a few loud chunks to be sure, so the first sound
        # of a word ("H" in "Hi") arrives before we're sure. The pre-roll saves it.
        self.pre_roll: deque = deque(maxlen=chunks_for(self.pre_roll_seconds))

    def feed(self, chunk: np.ndarray, db: float) -> bool:
        """Add one 20 ms chunk and its loudness. Returns True once the caller has finished."""
        loud = db > self.threshold_db

        if not self.started:
            self.pre_roll.append(chunk)
            self.loud_run = self.loud_run + 1 if loud else 0
            if self.loud_run >= chunks_for(self.start_seconds):
                self.started = True
                self.chunks = list(self.pre_roll)  # the speech so far, including the pre-roll
            return False

        self.chunks.append(chunk)
        self.quiet_run = 0 if loud else self.quiet_run + 1
        finished = self.quiet_run >= chunks_for(self.end_seconds)
        too_long = len(self.chunks) >= chunks_for(self.max_seconds)
        return finished or too_long

    def utterance(self) -> np.ndarray:
        """The speech, with most of the silence at the end trimmed off (keep 0.2 s)."""
        extra_quiet = max(0, self.quiet_run - chunks_for(0.2))
        kept = self.chunks[: len(self.chunks) - extra_quiet]
        return np.concatenate(kept) if kept else np.zeros(0, dtype=np.int16)

    @property
    def quiet_seconds(self) -> float:
        """How long the caller has been quiet at the end."""
        return self.quiet_run * CHUNK_MS / 1000


@dataclass
class Utterance:
    samples: np.ndarray
    speech_ended_at: float  # time.perf_counter() moment the caller actually stopped talking

    @property
    def seconds(self) -> float:
        return len(self.samples) / SAMPLE_RATE


class Listener:
    """Keeps the microphone open for the whole call and hands back one utterance at a time."""

    def __init__(self, device: int | None = None, margin_db: float = 15.0, end_seconds: float = 0.7):
        self.end_seconds = end_seconds
        # One stream for the whole call, so the mic's ~1 s wake-up (Stage 1) happens only once.
        self.stream = sound_card().InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16",
                                               blocksize=CHUNK_SAMPLES, device=device)
        self.stream.start()
        self.stream.read(int(WARMUP_SECONDS * SAMPLE_RATE))  # let the mic wake up

        # Measure the room: 1 second of background noise (please stay quiet!).
        levels = [loudness_db(self._read_chunk()) for _ in range(chunks_for(1.0))]
        self.noise_db = float(np.median(levels))
        # Speech = clearly louder than the room. The -55 dB floor stops a very quiet
        # room from making breathing count as speech.
        self.threshold_db = max(self.noise_db + margin_db, -55.0)

    def _read_chunk(self) -> np.ndarray:
        audio, _overflowed = self.stream.read(CHUNK_SAMPLES)
        return audio[:, 0]

    def listen(self) -> Utterance:
        """Wait for the caller to speak and finish. Returns what they said."""
        # Throw away audio that piled up while the bot was talking. Otherwise we'd
        # "hear" the bot's own voice from the speakers (an echo).
        if waiting := self.stream.read_available:
            self.stream.read(waiting)

        endpointer = Endpointer(self.threshold_db, end_seconds=self.end_seconds)
        while True:
            chunk = self._read_chunk()
            if endpointer.feed(chunk, loudness_db(chunk)):
                break
        speech_ended_at = time.perf_counter() - endpointer.quiet_seconds
        return Utterance(endpointer.utterance(), speech_ended_at)

    def close(self) -> None:
        self.stream.stop()
        self.stream.close()
