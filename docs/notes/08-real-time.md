# Stage 8: Real time

**Goal:** call the bot from a web browser like a real phone call. It should listen
**while** it talks, so the caller can interrupt it, use a proper speech detector, and
still use all the ears, brain, tools and safety rules from Stages 2-7.

**What I built**
- `voicebot/realtime.py`: our parts plugged into **Pipecat**:
  - `BrowserSerializer`: turns WebSocket messages into Pipecat frames and back
  - `LocalWhisperSTT`, `LocalPiperTTS`: our ears and mouth as Pipecat services
  - `BrainProcessor`: our brain (with tools) as a Pipecat processor, including interruption handling
  - `LatencyMeter`: measures the caller's wait and shows it on the page
  - `build_call()`: assembles one call's pipeline
- `voicebot/server.py`: the voice server (port 8001). It serves the page and runs one pipeline per call
- `voicebot/static/call.html`: the call page (mic in, speaker out, live transcript)
- `labs/08_realtime/fake_caller.py`: a pretend caller that tests the live server without a mic

Two services now work together: the **clinic API** (port 8000: appointments, identity,
audit) and the **voice server** (port 8001: live audio). The voice server is just another
client of the clinic API.

---

## 1. Why real time is different

Stage 5's bot was **half-duplex**, like a walkie-talkie: listen, then think, then talk, then
listen again. While it talked it was deaf, so you couldn't interrupt.

A real call is **full-duplex**: the bot must keep listening while it talks, transcribe,
think and speak at the same time, and react within a fraction of a second when the caller
cuts in. That needs everything running **concurrently**:
- **asyncio** runs many small jobs on one thread by switching between them while each waits.
- Slow, blocking work (Whisper, the brain's network calls, Piper) runs in **background
  threads** (`asyncio.to_thread`), so it never freezes the loop that's listening.

## 2. Pipecat in five words: frame, processor, pipeline, transport, serializer

- **Frame:** a small message. Some carry data (`InputAudioRawFrame` is 20 ms of mic audio,
  `TranscriptionFrame` is what the caller said, `TTSAudioRawFrame` is bot speech); others are
  signals (`UserStartedSpeakingFrame`, `InterruptionFrame`, `BotStoppedSpeakingFrame`).
  **System** frames (like interruptions) jump the queue.
- **Processor:** receives frames, does something, passes frames on.
- **Pipeline:** processors in a row:

```
browser mic -> transport in -> VAD -> ears -> turns -> brain -> mouth -> latency -> transport out -> browser
                              (Silero)        (whose turn?)
```

- **Transport:** the connection to the caller (here, a WebSocket). On the way out it **paces**
  audio at real speed, so the browser never holds more than a moment of it. That's what makes
  interruptions feel instant.
- **Serializer:** converts between WebSocket messages and frames. Ours: binary = 16 kHz 16-bit
  audio; text = small JSON events (`interrupt`, `user`, `bot`, `tool`, `latency`).

Pipecat does the plumbing. **Our** ears, brain, tools and mouth from Stages 2-7 plug in as
processors, so everything we built (the clinic hint, text cleanup, the confirmation rule,
identity checks) still applies.

## 3. Silero VAD

Stage 1's detector used **loudness**, and a click or cough fooled it. **Silero VAD** is a tiny
neural network trained to recognise **human speech**, which gives a probability for each
~30 ms of audio. Settings: `confidence=0.7`, `start_secs=0.2` (speech must last 0.2 s to
count) and `stop_secs=0.2` (0.2 s of quiet means "paused").

## 4. Taking turns (Pipecat 1.19)

- **A turn starts** when the VAD hears speech. This also **interrupts the bot** if it's talking.
- **A turn ends** after 0.6 s of quiet **and** a transcript. The ears transcribe **during**
  that 0.6 s wait, so the two overlap instead of adding up (in Stage 5 they happened one
  after the other).

**Frameworks change fast.** The original project used Pipecat 1.6. In 1.19 the
`allow_interruptions` setting is gone (turn strategies replaced it), serializers return
lists, and text-to-speech calls carry a `context_id`. Copying the original's code would have
failed. Reading the installed library's source is what worked.

## 5. Interruptions (barge-in), step by step

1. The caller talks over the bot, and Silero hears speech for 0.2 s.
2. The turn processor starts a new turn and **broadcasts an `InterruptionFrame`**.
3. The mouth stops making audio, and the transport drops what it had queued.
4. The serializer sends `{"type": "interrupt"}`, and the page's speaker **empties its
   queue instantly**.
5. The brain processor tidies the history:
   - a reply the caller **never heard** (still being written when they cut in) is dropped
     and removed from the history, because it was never "said";
   - a reply **cut off mid-way** is marked "(The caller interrupted before I finished saying
     this.)", so the brain knows.

**Echo:** with speakers, the mic also hears the bot. The page asks the browser for **echo
cancellation**, which subtracts the bot's own voice from the mic. Headphones avoid the
problem completely.

**Measured with the fake caller:** interruption noticed **0.34 s** after the caller started
talking over the bot, and its audio stopped **0.33 s** after. Most of that is Silero's 0.2 s.

## 6. The browser side

- One `AudioContext` at **16,000 samples per second**: the browser converts the mic for us.
- Two **AudioWorklets** (small programs on the browser's audio thread):
  - `mic-capture` turns decimal samples into 16-bit numbers and sends a **20 ms chunk**
    (320 samples) at a time;
  - `speaker` plays queued chunks and **empties the queue** on "clear".
- A **WebSocket** carries both directions at once: binary messages for audio, text messages
  for events. The original used the older `ScriptProcessor`, which browsers have deprecated.

## 7. Testing a live system with a fake caller

`fake_caller.py` phones the server exactly like the browser does. It speaks with our Piper
voice in real time (a 20 ms chunk every 20 ms, with silence in between) and checks a normal
turn and an interruption. It found **three bugs**:

1. **A sentence split into two turns.** The turn ended after "Hi, I'm John Doe" because there
   was *a* transcript, while the rest was still being transcribed. Pipecat's
   `ttfs_p99_latency` ("how long transcribing takes at worst") was unset, meaning "instant".
   Set to 2.0 s, the turn waits for the last piece.
2. **A missed turn, from frames arriving in an unexpected order.** "The caller stopped"
   arrived **just before** the transcript that triggered it, so the brain saw an empty turn.
   Fix: a transcript that arrives after the turn ended starts the reply, once per turn.
3. **A bug in the test itself.** The fake caller made its voice during the call, which
   blocked its own sending loop; the backlog then went out in a burst, making interruptions
   look impossibly fast (0.09 s). Fix: prepare the voice beforehand. **Check your measuring
   tool before trusting its numbers.**

Every test call also **ended its call session** on hang-up (checked in the `calls` table).

## 8. Latency in the live call

| Turn | Wait after the caller stopped |
|---|---|
| Plain question ("opening hours", "never mind") | **2.2-2.4 s** |
| Needs tools (verify identity + list appointments) | **4.3 s** |

Where it goes: about 1.5 s to finish the turn (VAD 0.2 s plus transcription about 1-1.3 s,
overlapping the 0.6 s wait), then the brain (about 0.6 s per round, and tool turns take 2-3
rounds), then the first sentence's audio (0.15-0.8 s, longer for long first sentences).

**Next improvements, biggest first:** faster or streaming speech-to-text; a short first
sentence ("Sure, one moment.") while tools run; a paid LLM plan without free-tier queueing.

---

## How this connects to the original project

| Original project | My version |
|---|---|
| Pipecat 1.6 (`allow_interruptions=True`) | Pipecat 1.19 (turn strategies); read the installed source to adapt |
| LLM run with `next(gen)` inside an async processor, which **blocks** the loop | Brain in a background thread; the pipeline keeps listening |
| Pushes an `InterruptionFrame` on every transcription | Interruptions come from Pipecat's turn processor (VAD start), with history tidied afterwards |
| Browser uses the deprecated `ScriptProcessor` and does its own downsampling | AudioWorklets; a 16 kHz AudioContext does the conversion |
| One server for API and voice | Two services: clinic API (8000) and voice server (8001) |
| Smart-turn model by default (heavier) | Speech-timeout turns, light enough for this laptop |

## Code walkthrough

- **`BrowserSerializer`:** audio frames become binary messages; `InterruptionFrame` becomes
  `{"type": "interrupt"}`; our event frames become JSON; binary from the browser becomes
  `InputAudioRawFrame`.
- **`LocalWhisperSTT.run_stt`:** raw 16-bit audio, then our ears in a thread, then a
  `TranscriptionFrame`.
- **`LocalPiperTTS.run_tts`:** our mouth's sentences in a thread, then Pipecat's helper
  converts 22,050/s to 16,000/s and makes frames.
- **`BrainProcessor`:** collects transcripts, starts **one** reply per turn once the turn has
  ended and there are words, runs the brain in a thread under a lock, drops stale replies,
  marks interrupted ones, and sends `user`, `tool` and `bot` events to the page.
- **`server.py`:** loads the ears and mouth once at startup. For each WebSocket it creates
  `ClinicTools` and a `Brain`, builds the pipeline, greets on connect, and ends the call
  session on disconnect.

---

## Interview questions I can answer now

**What's the difference between half-duplex and full-duplex voice bots?**
Half-duplex takes turns and can't hear while speaking. Full-duplex listens while speaking,
which needs a concurrent pipeline, echo cancellation and interruption handling.

**How does barge-in work in your bot?**
Silero detects the caller speaking. The turn processor broadcasts an interruption frame,
TTS stops, the transport drops queued audio, and the browser clears its playback queue. The
brain drops a reply that was never heard and marks one that was cut off. It's measured at
about 0.33 s.

**What is Pipecat and why use it?**
A framework for real-time voice pipelines: frames flowing through processors, with
transports, VAD, turn-taking and interruptions built in. I'd built the same parts by hand
first, so I plugged my own ears, brain and mouth into it.

**Why run the LLM in a thread inside an async pipeline?**
A blocking network call on the event loop freezes everything, including listening, so the
caller couldn't interrupt. The original project had that bug.

**How did you test a live, real-time system?**
A fake caller over the same WebSocket protocol, streaming synthetic speech in real time and
asserting on transcripts, tool calls, interruption timing and audio stopping. It found a
turn-splitting bug, a frame-ordering bug, and a flaw in my own measurement.

**What's your latency, and how would you improve it?**
2.2-2.4 s for simple turns and about 4.3 s when tools run. I'd make speech-to-text faster or
streaming, add a short filler sentence during tool calls, and remove free-tier queueing.

---

## Experiments to try
1. Call from Chrome and interrupt the bot halfway through a long answer.
2. Try with speakers, then headphones. Does the bot ever interrupt itself?
3. In `realtime.py`, change `turn_end_silence` to `0.3`, then `1.2`, and feel the difference.
4. Change `VADParams(start_secs=0.2)` to `0.5`: interruptions get harder to trigger
   (fewer false alarms from coughs, but slower).
5. Book an appointment by voice in the browser, then check `python -m clinic.manage show`.
