# Stage 5: The first voice bot

**Goal:** join the ears, brain and mouth into a bot you can actually talk to. It should
know when you've finished speaking, answer out loud as quickly as possible, survive
errors, and show where every bit of delay comes from.

**What I built**
- `voicebot/listener.py`: knows when you start and stop talking ("endpointing")
  - `Endpointer`: the decision logic, testable without a microphone
  - `Listener`: connects it to the real microphone for the whole call
- `voicebot/conversation.py`: `VoiceBot`, which greets, then takes turns: listen → hear → reply.
  `TurnTimes` records when each step finished.
- `labs/05_voice_bot/talk.py`: run the bot (or `--from-wav` for one turn from a recording)
- `tests/test_listener.py`: 8 checks for endpointing (52 tests in total)
- Fixes and upgrades: `play_stream()` can no longer freeze; `Brain.warm_up()`;
  `audio.loudness_db()`

---

## 1. Endpointing: knowing when you've finished

A phone bot can't say "press a key when you're done". It has to decide for itself, using
Stage 1's idea: chunks louder than the room are speech, quieter ones are silence.

| Setting | Value | Why |
|---|---|---|
| Room calibration | 1 s of quiet at the start | Every room and mic is different (Stage 1) |
| Speech threshold | room noise + 15 dB, never below -55 dB | Clearly louder than the room; the floor stops breathing counting in a silent room |
| Start | 3 loud chunks in a row (60 ms) | Ignores clicks, which fooled the Stage 1 detector |
| Pre-roll | keep 0.3 s from before the start | We're only sure speech started after 60 ms, so this saves the first sound of the first word |
| **End** | **0.7 s of quiet** | People pause 0.2-0.5 s between words |
| Max length | 15 s | Never listen forever |

**The big trade-off is the end silence.** Too short, and the bot interrupts while you pause
to think. Too long, and every reply starts with dead air. Try `--end-silence 0.4` and
`--end-silence 1.2` to feel both. Better bots use a model that predicts whether you've
*finished your thought* ("smart turn detection"), not just whether you're quiet.

**Logic separate from hardware.** `Endpointer` only sees chunks and loudness numbers, so
the tests feed it made-up numbers: a click doesn't start a turn, a 0.4 s pause doesn't end
one, 0.7 s of quiet does, the pre-roll reaches back exactly 15 chunks, and so on. One test
uses a real recording with silence around it and checks the whole request comes out as
one turn. `Listener` is the only part that touches the microphone.

**One mic stream for the whole call.** Opening the mic costs about 1 second of wake-up on
this laptop (Stage 1), so it's opened once, not every turn.

## 2. A turn is an assembly line

```
you speak ─► listener ─► ears ─► brain ─(pieces)─► splitter ─(sentences)─► mouth ─(audio)─► speakers
             0.7 s wait   ~1 s    first sentence ~0.25 s      first audio ~0.07 s
```

Steps 1 and 2 happen one after the other. From the brain onwards it's a **pipeline**:
`play_stream()`'s background "kitchen" thread pulls text from the brain, cuts it into
sentences and makes audio, while the main "waiter" thread plays it. So you hear
sentence 1 while sentence 2 is still being written.

## 3. The latency budget: where the silence comes from

Each turn prints a breakdown. From a recording (`--from-wav`):

| Step | Time |
|---|---|
| waiting to be sure you'd finished | 0.70 s *(live only)* |
| ears: speech to text | 1.00 s |
| brain: first sentence | 0.24 s |
| mouth: first audio | 0.07 s |
| speakers: start playing | ~0.05 s |
| **silence after you stopped** | **~2.0 s live** (1.31 s from a recording) |

Without streaming, the brain and mouth would have to finish the *whole* reply first, adding
about another second.

**Where to improve next, biggest first:**
1. **The ears (1 s):** tiny.en is about 0.5 s (less accurate), or transcribe *while* the
   caller is still talking (streaming speech-to-text), so little is left at the end.
2. **The end wait (0.7 s):** smart turn detection can reply sooner when a sentence is
   clearly finished.
3. The brain and mouth are already fast.

Production voice bots aim for under a second. Now I know exactly which parts to work on.

## 4. Taking turns and the echo problem

This bot is **half-duplex**, like a walkie-talkie: it doesn't listen while it's talking.
If it did, the mic would pick up the bot's own voice from the speakers and transcribe it
(an **echo**). Before each turn, `listen()` throws away any audio that piled up while
the bot was talking.

The cost: you can't interrupt the bot. Allowing that ("**barge-in**") needs **echo
cancellation**, which removes the bot's voice from the mic signal so only you are heard.
Browsers do this for video calls, which is part of why Stage 8 moves the bot into a browser.
Headphones avoid the echo entirely.

## 5. Making it robust

- **The frozen-bot bug.** In Stage 3, the kitchen thread only ran the mouth. Now it also
  runs the brain, which uses the internet and can fail. If the kitchen crashed, it never sent
  its "that's everything" signal, so the waiter waited forever and **the bot would freeze**.
  Now the signal is always sent (`finally`), and the error is passed to the main thread.
  Tested with a pretend internet failure.
- **Never go silent.** If every model fails, the bot says "Sorry, I'm having some trouble
  right now..." If the ears hear nothing, it asks you to repeat.
- **Load before the call.** All three parts load and warm up before the greeting.
- **Warm the connection.** A new secure (HTTPS) connection needs a "handshake" before the
  first request. `Brain.warm_up()` lists the models at startup (free), so the connection is
  already open when the first caller speaks.

---

## How this connects to the original project

| Original project | My version |
|---|---|
| Pipecat pipeline: Silero VAD (`start_secs=0.3`, `stop_secs=0.2`) and a `UserTurnProcessor` | Hand-built: a loudness endpointer and a two-thread pipeline. Same ideas, all visible |
| A browser page sends mic audio over a WebSocket | The laptop mic directly (the browser comes in Stage 8) |
| `LLMToolCallingProcessor` runs the LLM with `next(gen)` inside an async function, which **blocks** everything else while it waits for the network | The brain runs in its own thread, so playback never waits on it |
| Barge-in: Pipecat's `InterruptionFrame` stops the bot's audio | Not yet: half-duplex for now, barge-in in Stage 8 |

**Pipecat** is a framework that does this plumbing for you: audio in, VAD, speech-to-text,
LLM, text-to-speech, audio out, all as connected "processors" passing "frames". Building
it by hand first means I'll know what Pipecat does for me.

## Code walkthrough

**`voicebot/listener.py`**
1. `Endpointer.feed()`: before speech starts, it keeps a rolling pre-roll and counts loud
   chunks in a row; at 3, speech has started. After that, it counts quiet chunks in a row;
   at 35 (0.7 s), you've finished.
2. `Endpointer.utterance()` returns the speech, keeping 0.2 s of the trailing silence.
3. `Listener.__init__` opens the mic once, waits out its wake-up, and measures the room.
4. `Listener.listen()` throws away stale audio (the echo), then feeds 20 ms chunks to a
   fresh `Endpointer` until it says you've finished. It works out when you *actually*
   stopped: now, minus the quiet time.

**`voicebot/conversation.py`**
1. `VoiceBot.run()`: greet, then loop: listen, respond, print the timing report, stop
   after "goodbye".
2. `respond()`: ears first, then the brain's sentences go to `_speak()`. Errors turn into
   apologies.
3. `_brain_sentences()`: streams the brain's pieces through the `SentenceSplitter`.
4. `_speak()`: a generator that turns each sentence into audio, noting when the first
   sentence and first audio were ready. `play_stream()` runs it in the kitchen thread.

**`labs/05_voice_bot/talk.py`**: loads and warms up every part with timings, measures
the room, and starts the call. `--from-wav` runs one turn from a recording, which is how
I tested it without a microphone.

---

## Interview questions I can answer now

**Walk me through one turn of your voice bot.**
The listener detects when the caller stops talking (0.7 s of quiet). Whisper transcribes
it (~1 s). The LLM's reply streams in and is cut into sentences. Each sentence goes to
Piper, and its audio is played while the next is being made.

**What's endpointing, and what's the trade-off?**
Deciding when the caller has finished. A short silence threshold makes the bot interrupt
pauses; a long one adds dead air to every reply. I use 0.7 s, and smart turn models do better.

**What's your latency, and where does it go?**
About 2 s from the caller stopping to the bot starting: 0.7 s endpointing, 1.0 s
speech-to-text, 0.24 s to the LLM's first sentence, 0.07 s for its audio. Speech-to-text
is the next thing to speed up.

**How does the bot start speaking before the LLM has finished?**
A producer/consumer pipeline. A background thread streams LLM tokens, splits sentences
and synthesizes audio onto a queue, while the main thread plays from the queue.

**How do you stop the bot from hearing itself?**
It's half-duplex: it doesn't listen while speaking, and drops audio buffered during its
own speech. Supporting interruptions needs echo cancellation.

**What if the LLM fails in the middle of a reply?**
The error is passed from the worker thread to the main thread, and the bot apologizes
instead of freezing. I found the freeze risk while joining the parts and tested the fix
with a simulated failure.

**How did you test the turn-taking logic?**
I separated the decision logic from the microphone, so the tests feed it made-up loudness
values and a real recording padded with silence.

---

## Experiments to try
1. `talk.py --end-silence 0.4`: pause mid-sentence. Does it jump in?
2. `talk.py --end-silence 1.2`: does the wait feel slow?
3. `talk.py --whisper tiny.en`: faster ears. Watch the timing report and the mistakes.
4. Try with headphones, then with speakers.
5. During a call, turn off Wi-Fi and say something. You should hear the apology, not silence.
6. Pretend to book an appointment from start to finish, and listen to how it handles not
   being able to book yet.
