r"""
Stage 9 lab: several phone calls at the SAME time, against the real voice server.

The clinic API handled 200 callers at once (load_test.py). The voice side is a different
story: every call shares ONE set of ears (Whisper) and ONE mouth (Piper), both running on
this laptop's CPU, and ONE free Groq account for the brain. This script finds out what
happens when 1, then 2, then 3 people call at once and all speak at the same moment.

Each pretend caller (like Stage 8's fake caller):
  1. calls, and waits for the greeting
  2. asks the same question as everyone else, at the same moment (no tools, nothing booked)
  3. measures the silence after it stopped talking, in three parts:
        turn + ears : stopped talking -> the server shows what it heard
                      (the 0.6 s "has the caller finished?" wait, plus Whisper)
        brain       : heard -> the reply text is ready (Groq)
        mouth       : reply ready -> the first sound of it arrives (Piper)
  4. hangs up

Each question costs one Groq request (a few thousand tokens of the free plan's allowance).

How to run (database, clinic API and voice server all running, see README):
    .venv\Scripts\python labs\09_production\many_calls.py
    .venv\Scripts\python labs\09_production\many_calls.py --calls 1 4
"""

import argparse
import asyncio
import json
import time
from dataclasses import dataclass

import numpy as np
import websockets

from voicebot.audio import SAMPLE_RATE, resample
from voicebot.conversation import SORRY_TROUBLE
from voicebot.tts import TextToSpeech

URL = "ws://127.0.0.1:8001/ws"
CHUNK = SAMPLE_RATE * 20 // 1000  # 20 ms = 320 samples
QUESTION = "What are the opening hours for every doctor at the clinic?"


@dataclass
class Result:
    greeting: float | None = None  # call connected -> first sound of the greeting
    ears: float | None = None
    brain: float | None = None
    mouth: float | None = None
    model: str = ""
    problem: str = ""

    @property
    def silence(self) -> float | None:
        parts = (self.ears, self.brain, self.mouth)
        return None if None in parts else sum(parts)


class StartLine:
    """Lets every caller start talking at the same moment. A caller that fails (or is told
    the lines are busy) leaves the line, so the others aren't kept waiting for it."""

    def __init__(self, callers: int):
        self.waiting, self.go = callers, asyncio.Event()

    def leave(self) -> None:
        self.waiting -= 1
        if self.waiting == 0:
            self.go.set()

    async def ready(self) -> None:
        self.leave()
        await self.go.wait()


class Caller:
    """One pretend caller with a real-time "microphone": a 20 ms chunk every 20 ms."""

    def __init__(self, ws, question: np.ndarray):
        self.ws, self.question = ws, question
        self.start = time.perf_counter()
        self.queue: list[np.ndarray] = []
        self.speech_ended: float | None = None
        self.events: list[tuple[float, dict]] = []
        self.audio_times: list[float] = []

    def now(self) -> float:
        return time.perf_counter() - self.start

    async def keep_sending(self) -> None:
        next_send = time.perf_counter()
        while True:
            if self.queue:
                chunk = self.queue.pop(0)
                if not self.queue:
                    self.speech_ended = self.now()  # that was the last chunk of the question
            else:
                chunk = np.zeros(CHUNK, np.int16)
            await self.ws.send(chunk.tobytes())
            next_send += 0.02
            await asyncio.sleep(max(0.0, next_send - time.perf_counter()))

    async def keep_receiving(self) -> None:
        async for message in self.ws:
            if isinstance(message, bytes):
                self.audio_times.append(self.now())
            else:
                self.events.append((self.now(), json.loads(message)))

    def event(self, kind: str, after: float = 0.0) -> tuple[float, dict] | None:
        return next(((t, e) for t, e in self.events if e["type"] == kind and t >= after), None)

    def sound_after(self, moment: float) -> float | None:
        return next((t for t in self.audio_times if t >= moment), None)

    async def wait_until(self, check, timeout: float, what: str):
        deadline = self.now() + timeout
        while not (found := check()):
            if self.now() > deadline:
                raise TimeoutError(what)
            if error := self.event("error"):
                raise RuntimeError(f"server said: {error[1]['text']}")
            await asyncio.sleep(0.02)
        return found

    async def wait_for_quiet(self, seconds: float = 1.0) -> None:
        while not self.audio_times or self.now() - self.audio_times[-1] < seconds:
            await asyncio.sleep(0.05)


async def one_call(question: np.ndarray, line: StartLine, result: Result) -> None:
    on_the_line = True
    try:
        async with websockets.connect(URL, max_size=None) as ws:
            caller = Caller(ws, question)
            tasks = [asyncio.create_task(caller.keep_sending()), asyncio.create_task(caller.keep_receiving())]
            try:
                result.greeting = await caller.wait_until(lambda: caller.sound_after(0), 60, "no greeting")
                await caller.wait_for_quiet()

                on_the_line = False
                await line.ready()  # everyone asks at the same moment
                asked = caller.now()
                caller.queue.extend(question)

                heard_at, _ = await caller.wait_until(lambda: caller.event("user", asked), 60, "never heard")
                bot_at, bot = await caller.wait_until(lambda: caller.event("bot", asked), 60, "never replied")
                sound_at = await caller.wait_until(lambda: caller.sound_after(bot_at), 30, "reply never spoken")
                result.ears = heard_at - caller.speech_ended
                result.brain, result.mouth = bot_at - heard_at, sound_at - bot_at
                result.model = bot.get("model", "")
                if bot["text"] == SORRY_TROUBLE:
                    result.problem = "the brain failed (Groq), so it apologised"
                await caller.wait_for_quiet()
            finally:
                for task in tasks:
                    task.cancel()
    except Exception as error:  # noqa: BLE001 - record any failure, keep the other calls going
        if on_the_line:
            line.leave()
        result.problem = result.problem or f"{type(error).__name__}: {error}"


async def run_round(calls: int, question: np.ndarray) -> list[Result]:
    line = StartLine(calls)
    results = [Result() for _ in range(calls)]
    await asyncio.gather(*(one_call(question, line, r) for r in results))
    return results


def spread(values: list[float]) -> str:
    """'average / worst' for a column."""
    return f"{np.mean(values):4.2f} / {max(values):4.2f}" if values else "   -   "


def main() -> None:
    parser = argparse.ArgumentParser(description="Several voice calls at the same time.")
    parser.add_argument("--calls", type=int, nargs="+", default=[1, 2, 3], help="calls at once, one round each")
    args = parser.parse_args()

    print("Preparing the callers' voice...")
    mouth = TextToSpeech()
    audio = resample(mouth.speak(QUESTION), mouth.sample_rate, SAMPLE_RATE)
    question = np.concatenate([audio, np.zeros(-len(audio) % CHUNK, np.int16)]).reshape(-1, CHUNK)
    print(f'Everyone asks: "{QUESTION}"\nSeconds, shown as average / worst:\n')

    print(f"{'calls':>5} {'answered':>9} {'greeting':>12} {'turn + ears':>12} {'brain':>12} "
          f"{'mouth':>12} {'SILENCE':>12}   models")
    for calls in args.calls:
        results = asyncio.run(run_round(calls, question))
        good = [r for r in results if r.silence is not None and not r.problem]
        column = lambda name: [getattr(r, name) for r in results if getattr(r, name) is not None]  # noqa: E731
        print(f"{calls:>5} {len(good):>5}/{calls:<3} {spread(column('greeting')):>12} {spread(column('ears')):>12} "
              f"{spread(column('brain')):>12} {spread(column('mouth')):>12} "
              f"{spread([r.silence for r in good]):>12}   {', '.join(sorted({r.model for r in results if r.model}))}")
        for r in results:
            if r.problem:
                print(f"{'':>8}problem: {r.problem}")
        time.sleep(3)  # let the server tidy up the finished calls


if __name__ == "__main__":
    main()
