r"""
Stage 8 lab: a pretend caller that phones the voice server over the WebSocket,
exactly like the browser does, so the live pipeline can be tested without a mic.

It speaks with a computer voice (our own mouth), streams it in real time (one
20 ms chunk every 20 ms, with silence in between, like a real microphone), and
prints everything the server sends back. It checks:
  1. a normal turn: was it heard, did the bot use its tools and reply, how long did we wait?
  2. an interruption: talking over the bot must make it stop.

It uses the REAL clinic database (it's John Doe checking his appointments, which
doesn't change anything).

How to run (with the database, clinic API and voice server all running):
    .venv\Scripts\python labs\08_realtime\fake_caller.py
Another server, such as the Stage 14 container (which needs its access code):
    .venv\Scripts\python labs\08_realtime\fake_caller.py --url ws://127.0.0.1:7860/ws --code <the code>
"""

import argparse
import asyncio
import json
import sys
import time

import numpy as np
import websockets

from voicebot.audio import SAMPLE_RATE, resample
from voicebot.tts import TextToSpeech

URL = "ws://127.0.0.1:8001/ws"
CHUNK = SAMPLE_RATE * 20 // 1000  # 20 ms = 320 samples


LINES = {
    "hello": "Hi, I'm John Doe, born May fifteenth, nineteen eighty five. What appointments do I have?",
    "hours": "What are the opening hours for every doctor at the clinic?",
    "stop": "Sorry, stop, never mind.",
}


def voice_lines(mouth: TextToSpeech) -> dict[str, np.ndarray]:
    """Make the caller's audio BEFORE the call. Making it during the call blocked the sending
    loop for a moment, and the backlog then went out in one burst, which made the
    interruption look faster than it really was."""
    voiced = {}
    for name, text in LINES.items():
        audio = resample(mouth.speak(text), mouth.sample_rate, SAMPLE_RATE)
        voiced[name] = np.concatenate([audio, np.zeros(-len(audio) % CHUNK, np.int16)]).reshape(-1, CHUNK)
    return voiced


class FakeCaller:
    def __init__(self, ws, voiced: dict[str, np.ndarray]):
        self.ws, self.voiced = ws, voiced
        self.queue: list[np.ndarray] = []      # 20 ms chunks waiting to be "spoken"
        self.start = time.perf_counter()
        self.events: list[tuple[float, dict]] = []
        self.audio_times: list[float] = []     # when each piece of bot audio arrived

    def now(self) -> float:
        return time.perf_counter() - self.start

    def say(self, name: str) -> float:
        """Start speaking one of the prepared lines into the call. Returns when it starts."""
        self.queue.extend(self.voiced[name])
        print(f"{self.now():6.2f}s  CALLER: {LINES[name]}")
        return self.now()

    async def keep_sending(self) -> None:
        """Like a real mic: a chunk every 20 ms, speech if there is some, silence otherwise."""
        next_send = time.perf_counter()
        while True:
            chunk = self.queue.pop(0) if self.queue else np.zeros(CHUNK, np.int16)
            await self.ws.send(chunk.tobytes())
            next_send += 0.02
            await asyncio.sleep(max(0.0, next_send - time.perf_counter()))

    async def keep_receiving(self) -> None:
        async for message in self.ws:
            if isinstance(message, bytes):
                self.audio_times.append(self.now())
            else:
                event = json.loads(message)
                self.events.append((self.now(), event))
                print(f"{self.now():6.2f}s  {event['type'].upper():<9} {event.get('text', event.get('seconds', ''))}")

    def bot_speaking(self) -> bool:
        return bool(self.audio_times) and self.now() - self.audio_times[-1] < 0.3

    async def wait_for_bot_to_finish(self, timeout: float = 40) -> None:
        """Wait until the bot has started talking and then gone quiet for a second."""
        started = self.now()
        while not self.bot_speaking():
            if self.now() - started > timeout:
                raise TimeoutError("the bot never answered")
            await asyncio.sleep(0.05)
        while self.now() - self.audio_times[-1] < 1.0:
            await asyncio.sleep(0.05)

    async def wait_for_bot_to_start(self, timeout: float = 40) -> float:
        started = self.now()
        while not self.bot_speaking():
            if self.now() - started > timeout:
                raise TimeoutError("the bot never answered")
            await asyncio.sleep(0.02)
        return self.now()

    def first(self, kind: str, after: float) -> tuple[float, dict] | None:
        return next(((t, e) for t, e in self.events if e["type"] == kind and t >= after), None)


async def main() -> None:
    # The bot's replies can contain characters like a non-breaking hyphen, which Windows'
    # console can't print when the output goes through a pipe. UTF-8 can print anything.
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Call the voice server with a computer voice.")
    parser.add_argument("--url", default=URL, help=f"the server's WebSocket (default {URL})")
    parser.add_argument("--code", default="", help="the access code, if the server needs one")
    args = parser.parse_args()
    print("Preparing the caller's voice...")
    voiced = voice_lines(TextToSpeech())
    print(f"Calling {args.url}\n")
    async with websockets.connect(args.url, max_size=None) as ws:
        # Like the call page: the first message is the hello with the access code.
        await ws.send(json.dumps({"type": "hello", "code": args.code}))
        caller = FakeCaller(ws, voiced)
        tasks = [asyncio.create_task(caller.keep_sending()), asyncio.create_task(caller.keep_receiving())]

        await caller.wait_for_bot_to_finish()  # the greeting

        # ---- 1. A normal turn ----
        asked = caller.say("hello")
        await caller.wait_for_bot_to_finish()
        heard = caller.first("user", asked)
        tools = [e["text"].split("(")[0].replace("[tool] ", "") for t, e in caller.events
                 if e["type"] == "tool" and t >= asked]
        latency = caller.first("latency", asked)

        # ---- 2. Talk over the bot ----
        caller.say("hours")
        bot_started = await caller.wait_for_bot_to_start()
        await asyncio.sleep(1.0)        # let it talk for a second...
        cut_in = caller.say("stop")     # ...then talk over it
        interrupt = caller.first("interrupt", cut_in)
        while interrupt is None and caller.now() - cut_in < 5:
            await asyncio.sleep(0.02)
            interrupt = caller.first("interrupt", cut_in)
        # Wait for its answer to "never mind" (a new reply after we cut in).
        while caller.first("bot", cut_in) is None and caller.now() - cut_in < 20:
            await asyncio.sleep(0.05)
        await caller.wait_for_bot_to_finish()
        after_interrupt = caller.first("bot", cut_in)

        for task in tasks:
            task.cancel()

    # Did the bot's audio actually stop? Find the last piece of the OLD reply that arrived
    # after we cut in (before the bot's next reply started).
    stopped_at = None
    if interrupt:
        next_reply = after_interrupt[0] if after_interrupt else caller.now()
        old_reply_audio = [t for t in caller.audio_times if cut_in <= t < next_reply]
        stopped_at = max(old_reply_audio, default=cut_in)

    print("\n==== Results ====")
    print(f"Heard the caller as  : {heard[1]['text'] if heard else 'NOTHING'}")
    print(f"Tools it used        : {', '.join(tools) or 'none'}")
    print(f"Waited after speaking: {latency[1]['seconds'] if latency else '?'} s")
    if interrupt:
        print(f"Interruption noticed : {interrupt[0] - cut_in:.2f} s after the caller started talking over it")
        print(f"Bot audio stopped    : {max(0.0, stopped_at - cut_in):.2f} s after the caller cut in")
    else:
        print("Interruption noticed : NO (the bot kept talking)")
    print(f"(The bot had been speaking for {cut_in - bot_started:.1f} s when the caller cut in.)")
    print(f"Its reply after that : {after_interrupt[1]['text'] if after_interrupt else 'none'}")


if __name__ == "__main__":
    asyncio.run(main())
