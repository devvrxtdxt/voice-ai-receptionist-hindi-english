# Stage 10: The call screen (a showcase UI)

**Goal:** a call page that *shows* the engineering while you talk: what the bot hears,
how long each stage takes, which tools it uses, and the clinic's schedule changing live.
It's built to be the first thing an interviewer sees.

**What I built**
- `voicebot/static/call.html`: the page's structure (four panels)
- `voicebot/static/call.css`: the look (dark glass panels, one colour per pipeline stage)
- `voicebot/static/call.js`: calls, audio, server events, and all the live panels
- `voicebot/static/orb.js`: the animated voice orb, drawn on a `<canvas>`
- `voicebot/static/worklets.js`: the audio worklets (mic capture, speaker), now in their own file
- Server side: richer live events (`voicebot/realtime.py`), a public `/schedule` endpoint
  (`clinic/api.py`, `booking.schedule_board`), and the voice server passes it through (`voicebot/server.py`)

No framework and no build step: plain HTML, CSS and JavaScript modules. The page is small,
it loads instantly, and the Docker image needs no Node.js.

---

## 1. The four panels

| Panel | What it shows | Where the data comes from |
|---|---|---|
| **The call** | A glowing orb: cyan while you talk, violet while it thinks, pink while it speaks | The browser's own audio analysers, plus the server's events |
| **Conversation** | Chat bubbles, plus a card for every tool call (✓ verified, ⏳ waiting for your yes, ✗ refused) | `user`, `bot` and `tool` events |
| **Under the hood** | Mic → Silero VAD → Whisper → Groq LLM → Piper → speaker; each stage lights up while it works, with its milliseconds. A bar per turn splits the silence by stage | Timings measured on the server and in the browser |
| **Clinic schedule** | Every doctor's slots for the next 6 working days; a slot flashes pink the moment the bot books or cancels it | `GET /schedule` |

## 2. One WebSocket, two kinds of message

The browser and the voice server share one WebSocket for the whole call:
- **Binary messages** are audio: your mic going up, the bot's voice coming down.
- **Text messages** are JSON events, each with a `type`:

| Event | Extra data | Used for |
|---|---|---|
| `listening` | `on` | Silero VAD + the turn rules: you started / finished a turn |
| `user` | `text`, `ears_ms`, `ears_pieces` | What Whisper heard, and how long its last piece took |
| `tool` | `name`, `args`, `result` | A tool card (the birth date is hidden **on the server**, so it never reaches the browser) |
| `bot` | `text`, `model`, `brain_ms` | The reply, which model wrote it, how long the LLM took |
| `latency` | `seconds` | Total silence between you stopping and the bot starting |
| `interrupt` |  | You talked over the bot: drop its unplayed audio |
| `error` | `text` | For example, "All our lines are busy" |

## 3. The orb

- Drawn on a `<canvas>` about 60 times a second (`requestAnimationFrame`).
- An **AnalyserNode** (part of the browser's Web Audio) gives two things each frame:
  - the waveform, from which I compute **loudness** (root mean square, RMS);
  - the strength of each **pitch band** (an FFT), which becomes the ring of bars.
- The orb's edge is a circle pushed in and out by a few sine waves; louder sound means
  bigger waves. Three such layers are blended with `screen`, so overlaps glow.
- Values **ease** toward their targets each frame (rising fast, falling slowly), so nothing
  jumps. Colours fade between states the same way.
- If the computer is set to reduce motion, the page respects it (`prefers-reduced-motion`).

**Small upgrade:** the speaker worklet now *tells* the page when the bot's voice starts and
stops. The old page guessed from "did audio arrive in the last 0.4 s?".

## 4. Where each number comes from (and keeping them honest)

| Number | Measured | How |
|---|---|---|
| Whisper | on the server | the Transcript's `seconds_taken`, carried along on Pipecat's `TranscriptionFrame` |
| LLM + tools | on the server | timer around the brain call, sent in the `bot` event |
| Piper | in the browser | from the `bot` event to the first audio bytes of the reply |
| Total silence | on the server | the `LatencyMeter` from Stage 8 |
| Turn end + Whisper (bar) | worked out | total − LLM − Piper |

**A misleading number I caught while testing:** the first version showed "Whisper 6413 ms".
Whisper had heard that sentence in **5 pieces** (the VAD cuts at each pause), and the server
was *adding up* all five. But Whisper transcribes each piece **while you're still talking**,
so only the last piece adds to your wait. The page now shows the last piece's time (1203 ms)
and says "heard in 5 pieces". A number on a dashboard has to measure what its label says.

## 5. The live schedule

- **New endpoint `GET /schedule`** on the clinic API: every slot, marked free, booked or past.
  It shows **when** slots are taken, never **by whom**, so it's as public as availability.
- The browser gets it **through the voice server** (`/schedule` there calls the clinic API).
  The page talks to one server only: no cross-origin rules (CORS) to open, and the clinic
  API never has to face the browser.
- After a tool card says Booked, Cancelled or Moved, the page fetches the board again and
  **compares** it with the last one, and changed slots flash pink.

**A bug I caught while testing:** after one booking, all 5 booked slots flashed. The page
remembered slots by **time only**, but doctors share the same times. "Monday 11:00" held
whichever doctor was drawn last, so every other doctor's 11:00 looked "changed". The key is
now doctor + time. With the old code, even the 30-second refresh would have flashed slots
that hadn't changed.

## 6. Testing a voice UI without a microphone

The built-in browser I tested in has no microphone, so I gave it a pretend one. I replaced
`navigator.mediaDevices.getUserMedia` (only for that test) with a function that returns a
stream playing prepared caller lines, recorded with our own Piper voice. Then I ran a full
call: verify, list appointments, book (with the read-back), cancel, and an interruption.
I took screenshots at each step and checked the page's contents with JavaScript.
The same idea as Stage 8's fake caller, one level up. It found the two bugs above.

## 7. Safety in the page

- Everything that came from speech or the LLM goes in with **`textContent`**, which can never
  become HTML. Everything else passes through `escape()` first. So a reply containing
  `<script>` would show up as text, not run.
- Birth dates are hidden on the server, before the event is sent.
- The schedule endpoint returns no patient information at all (there's a test for that).

---

## How to demo it in an interview (2 minutes)

1. Open http://127.0.0.1:8001. Point at the four panels and the stack badges.
2. Press **Call**. "Notice the orb: cyan when I speak, violet when it thinks, pink when it talks."
3. Say: *"Hi, I'm John Doe, born May 15th, 1985. What appointments do I have?"* Point at
   **Verify identity ✓** and **Look up appointments**: "The model chose those tools itself.
   Patient data is locked until that first card turns green."
4. Say: *"Book me with Dr. Brown on Monday at 11."* Point at the amber **"Waiting for your yes"**:
   "That rule is in the code, not just the prompt. The model *can't* book until I've heard
   the details." Say yes, then scroll to the schedule and watch the slot flash.
5. Ask something long (*"What are the opening hours for every doctor?"*) and talk over it.
   "It stops in about a third of a second."
6. Point at **Under the hood**: "About 3 seconds of silence per turn: here's where it goes,
   and here's what I'd do about each part." (Streaming speech-to-text, a faster LLM tier, and
   speaking the first sentence sooner.)

## Interview questions I can answer now

**How does the UI know what's happening inside the pipeline?**
The same WebSocket that carries the audio carries small JSON events. Pipecat processors send
them as urgent transport messages, so they don't wait behind the audio.

**How does the orb react to the voice?**
Web Audio AnalyserNodes on the mic and on the bot's output. RMS gives loudness, and FFT bands
give the bars. It's drawn on a canvas with requestAnimationFrame, with easing so it's smooth.

**Why no React?**
One page, four panels, no shared state between pages. Plain JavaScript modules keep it fast
and dependency-free, and the Docker image needs no build step. With more pages or a team, I'd
use a framework.

**How did you test it?**
A pretend microphone that plays recorded caller lines into a real call, then screenshots and
DOM checks at each step. It caught a misleading metric and a key-collision bug.

**How do you stop the page from leaking patient data?**
The birth date is hidden on the server before any event is sent, the schedule never includes
names, and transcripts go in as text, never HTML.

## Experiments to try
1. Turn on your computer's "reduce motion" setting and reload: the orb calms down.
2. Book from one browser tab and watch the schedule in another (it refreshes every 30 s between calls).
3. Open three tabs and call from all of them: watch the lines dots in the header fill up, and the fourth get "busy".
4. In `orb.js`, change the `PALETTE` colours and make it your own.
