"""
Automatic checks for the endpointing logic in voicebot/listener.py.

The Endpointer only sees chunks and loudness numbers, so we can test it with
made-up numbers: no microphone needed. LOUD and QUIET are loudness values on
either side of the -45 dB threshold.
"""

from pathlib import Path

import numpy as np
from faster_whisper import decode_audio

from voicebot.audio import loudness_db
from voicebot.listener import CHUNK_SAMPLES, Endpointer

THRESHOLD, LOUD, QUIET = -45.0, -30.0, -60.0


def chunk(number: int) -> np.ndarray:
    """A 20 ms chunk filled with its own number, so we can tell chunks apart later."""
    return np.full(CHUNK_SAMPLES, number, dtype=np.int16)


def feed(endpointer: Endpointer, levels: list[float]) -> int | None:
    """Feed chunks with these loudness levels. Returns the chunk number where it finished."""
    for number, db in enumerate(levels):
        if endpointer.feed(chunk(number), db):
            return number
    return None


def test_a_click_does_not_start_a_turn():
    endpointer = Endpointer(THRESHOLD)
    assert feed(endpointer, [QUIET] * 10 + [LOUD] * 2 + [QUIET] * 100) is None
    assert not endpointer.started


def test_three_loud_chunks_in_a_row_start_a_turn():
    endpointer = Endpointer(THRESHOLD)
    feed(endpointer, [QUIET] * 10 + [LOUD] * 3)
    assert endpointer.started


def test_finishes_after_0_7_seconds_of_quiet():
    levels = [LOUD] * 25 + [QUIET] * 100
    finished_at = feed(Endpointer(THRESHOLD), levels)
    assert finished_at == 25 + 35 - 1  # the 35th quiet chunk (35 x 20 ms = 0.7 s)


def test_a_short_pause_between_words_does_not_end_the_turn():
    levels = [LOUD] * 25 + [QUIET] * 20 + [LOUD] * 25 + [QUIET] * 100  # 0.4 s pause
    endpointer = Endpointer(THRESHOLD)
    finished_at = feed(endpointer, levels)
    assert finished_at == 25 + 20 + 25 + 35 - 1  # only the final 0.7 s silence ends it


def test_pre_roll_keeps_the_start_of_the_first_word():
    levels = [QUIET] * 40 + [LOUD] * 25 + [QUIET] * 100
    endpointer = Endpointer(THRESHOLD)
    feed(endpointer, levels)
    first_kept = int(endpointer.utterance()[0])
    # Speech was confirmed at chunk 42; the 0.3 s (15 chunk) pre-roll reaches back to chunk 28.
    assert first_kept == 28


def test_utterance_keeps_only_0_2_seconds_of_trailing_silence():
    levels = [LOUD] * 25 + [QUIET] * 100
    endpointer = Endpointer(THRESHOLD, pre_roll_seconds=0.06)  # pre-roll = just the 3 starting chunks
    feed(endpointer, levels)
    assert len(endpointer.utterance()) == (25 + 10) * CHUNK_SAMPLES  # 10 chunks = 0.2 s


def test_stops_listening_after_the_maximum_length():
    finished_at = feed(Endpointer(THRESHOLD, max_seconds=2.0), [LOUD] * 1000)
    assert finished_at is not None and finished_at < 110  # about 2 s of chunks, not 1000


def test_real_recording_with_silence_around_it():
    """The computer-voice booking request (6.4 s), with 1 s of silence before and 2 s after."""
    wav = Path(__file__).parents[1] / "labs" / "02_ears" / "test_audio" / "sample_booking_request.wav"
    speech = (decode_audio(str(wav), sampling_rate=16000) * 32767).astype(np.int16)
    audio = np.concatenate([np.zeros(16000, np.int16), speech, np.zeros(32000, np.int16)])

    endpointer = Endpointer(threshold_db=-45.0)
    finished = False
    for start in range(0, len(audio) - CHUNK_SAMPLES, CHUNK_SAMPLES):
        piece = audio[start : start + CHUNK_SAMPLES]
        if endpointer.feed(piece, loudness_db(piece)):
            finished = True
            break
    assert finished
    seconds = len(endpointer.utterance()) / 16000
    assert 5.5 < seconds < 7.5, seconds  # the whole request as one turn, not cut at a pause
