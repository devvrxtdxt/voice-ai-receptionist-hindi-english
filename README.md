# Voice AI Receptionist (English + हिंदी)

A real-time voice receptionist for a clinic. You call it from the browser and talk, in
**English, Hindi or Hinglish**. It understands you, checks who you are, and **books, moves
or cancels real appointments** in a database, and answers questions about the clinic from
its own documents (RAG). You can interrupt it mid-sentence, like a person. The safety rules (identity, read-back before any change, no double bookings) are
enforced **in code**, not just asked for in the prompt.

![The call screen: a Hindi and an English turn, the live pipeline, and the clinic's schedule](assets/call-screen-hindi-english.jpg)

## Highlights

- **Real time and interruptible.** Silero VAD and a Pipecat pipeline over a WebSocket.
  Talk over the bot and it stops within about a third of a second.
- **Hindi, English and Hinglish.** Whisper large-v3-turbo (on Groq) detects each turn's
  language. The bot answers in that language, writing Hindi in Devanagari, and a Hindi or
  English Piper voice is picked for every sentence. Callers can switch languages mid-call.
- **An LLM that takes real actions, safely.** Tools check free times, verify identity,
  register new patients, and book, move or cancel. A booking only happens after the details
  are read back and the caller says yes, *on a later turn*, and the code enforces that.
  The model never sees patient IDs. Scripted attacks (snooping, prompt injection,
  birth-date guessing) are part of the evaluation.
- **Answers from the clinic's documents (RAG).** Fees, insurance, test preparation and so on
  come from the clinic's own pages, through embedding search with a relevance gate. The bot
  names the source and says "I don't have that information" rather than guessing. Measured on
  48 questions, including a held-out set (which caught an overfitted "hybrid" setting).
- **No double bookings, even under load.** PostgreSQL exclusion constraints plus row locks.
  A load test with 200 simultaneous callers found a deadlock between FastAPI's thread pool
  and the database connection pool. It's fixed, and a test guards against it coming back.
- **A screen that shows the engineering.** Each pipeline stage lights up with its timing,
  every tool call appears as a card, and the schedule updates live.
- **Production basics.** Docker Compose (non-root image, models built in, health checks),
  a limit on calls at once ("all our lines are busy"), an append-only audit log with no
  birth dates or phone numbers in it, and 166 automated tests.
- **A public demo link in one command.** The whole app in one container, behind a free
  Cloudflare tunnel (https, no open ports), locked with an access code so strangers can't
  use up the free AI quota.

![A booking: the bot reads the details back and waits for a yes, then books](assets/booking-with-tool-cards.jpg)

## How it fits together

```
Browser (mic + speaker, AudioWorklets, 16 kHz)
   |  one WebSocket: audio both ways + JSON events for the screen
Voice server (FastAPI + Pipecat), one pipeline per call:
   Silero VAD -> Whisper (Groq, or the laptop's) -> turn detection -> LLM + tools (Groq)
   -> Piper (English or Hindi voice) -> back to the browser
   |  HTTP, with a per-call token
Clinic API (FastAPI): identity, booking, schedule, audit log, document search (RAG)
   |
PostgreSQL: appointments that can never overlap, calls, an append-only audit log
```

**Built with:** Python, Pipecat, Silero VAD, faster-whisper and Whisper large-v3-turbo,
Groq (gpt-oss-120b with fallbacks), Piper TTS, fastembed (bge-small-en-v1.5), FastAPI,
PostgreSQL, Docker, plain JavaScript (Web Audio, Canvas), pytest.

## Try it (Docker)

You need Docker Desktop and a free [Groq](https://console.groq.com) API key.

```powershell
copy .env.example .env      # then put your Groq key and a database password in .env
docker compose --profile app up -d --build
```

Open http://127.0.0.1:8001 in Chrome or Edge, press the green button, and say, for example,
*"Hi, I'm John Doe, born May 15th, 1985. What appointments do I have?"* or
*"नमस्ते, मुझे सोमवार को डॉक्टर मेहता से मिलना है।"* All patients in the sample data are made up.

---

## How it was built: 14 stages

I built this step by step, to understand every part. Each stage has small experiments in
`labs/`, and the measurements behind each decision are in the code's comments.

| # | Stage | What you learn | Status |
|---|---|---|---|
| 1 | Audio basics | How sound becomes numbers; record, save, play, measure loudness | Done |
| 2 | Ears | Speech-to-text with faster-whisper | Done |
| 3 | Mouth | Text-to-speech with Piper | Done |
| 4 | Brain | Chatting with an LLM on Groq | Done |
| 5 | First voice bot | Ears + brain + mouth in a loop | Done |
| 6 | Database and API | Postgres + FastAPI, booking without double-booking | Done |
| 7 | Tool calling | Letting the LLM ask the code to book appointments, safely | Done |
| 8 | Real time | Silero VAD, Pipecat, browser calls, interruptions | Done |
| 9 | Production | Load tests, a deadlock fix, call limits, packaging, Docker | Done |
| 10 | Call screen | A live orb, the pipeline lit up stage by stage, tool cards, a live schedule | Done |
| 11 | New patients | Registering new callers by voice, safely (read-back, no duplicates, attempt limits) | Done |
| 12 | Hindi + Hinglish | Cloud Whisper (Groq), a Hindi voice, replies in the caller's language | Done |
| 13 | Knowledge base (RAG) | Answers from the clinic's documents: embeddings, a relevance gate, measured | Done |
| 14 | Going live | The app in one container, a public https link (Cloudflare Tunnel), an access code | Done |

## Setup (Windows, PowerShell)

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[mic,dev]"
```

This installs the project itself (so `voicebot` and `clinic` can be imported from anywhere),
the libraries in `requirements.txt`, plus the microphone (`mic`) and test (`dev`) extras.
Then copy `.env.example` to `.env` and put your Groq API key in `.env`. It's private, and git never saves it.

## Run Stage 1

```powershell
.venv\Scripts\python labs\01_audio\record.py
.venv\Scripts\python labs\01_audio\inspect_audio.py
```

## Run Stage 2

```powershell
.venv\Scripts\python labs\02_ears\listen.py
.venv\Scripts\python labs\02_ears\transcribe.py
.venv\Scripts\python labs\02_ears\compare_models.py
```

## Run Stage 3

```powershell
.venv\Scripts\python labs\03_mouth\say.py
.venv\Scripts\python labs\03_mouth\stream_vs_wait.py --play
.venv\Scripts\python labs\03_mouth\round_trip.py
```

## Run Stage 4

```powershell
.venv\Scripts\python labs\04_brain\chat.py
.venv\Scripts\python labs\04_brain\raw_request.py
.venv\Scripts\python labs\04_brain\compare_models.py
```

## Run Stage 5: talk to the bot

```powershell
.venv\Scripts\python labs\05_voice_bot\talk.py
```

## Run Stage 6: the database and API

Start Docker Desktop first, then:

```powershell
docker compose up -d
.venv\Scripts\python -m clinic.manage migrate
.venv\Scripts\python -m clinic.manage seed
.venv\Scripts\python -m clinic.manage show
.venv\Scripts\python -m uvicorn clinic.api:app --port 8000
```

Then open http://127.0.0.1:8000/docs. When you're done: `docker compose stop`, then quit Docker Desktop to free memory.

## Run Stage 7: the bot books for real

With the database and API running (Stage 6):

```powershell
.venv\Scripts\python labs\07_tools\chat.py
.venv\Scripts\python labs\07_tools\scenarios.py
.venv\Scripts\python labs\05_voice_bot\talk.py
```

Test patients (all fictional) are in `clinic/seed.py`, for example John Doe, born May 15, 1985.

## Run Stage 8: call from the browser

Three things must be running, each in its own terminal (Docker Desktop started first):

```powershell
docker compose up -d
.venv\Scripts\python -m uvicorn clinic.api:app --port 8000
.venv\Scripts\python -m uvicorn voicebot.server:app --port 8001
```

Then open http://127.0.0.1:8001 in Chrome or Edge and press **Call**. You can speak English, Hindi
or Hinglish (the ears run on Groq; start the voice server with `EARS=local` to keep audio on the laptop,
English only). The page shows the call live:
a voice orb, the conversation with every tool the bot uses, each pipeline stage with its timing,
and the clinic's schedule changing as the bot books. To test without a mic:

```powershell
.venv\Scripts\python labs\08_realtime\fake_caller.py
```

## Run Stage 9: load tests and Docker

**Many callers at once on the clinic API** (only the database needs to be running; it uses
its own throwaway database and its own copy of the API on port 8002):

```powershell
.venv\Scripts\python labs\09_production\load_test.py
```

**Several voice calls at once** (database, clinic API and voice server running, as in Stage 8):

```powershell
.venv\Scripts\python labs\09_production\many_calls.py
```

**Everything in Docker** (stop the two servers from Stage 8 first, since they use the same ports):

```powershell
docker compose --profile app up -d --build
```

Then open http://127.0.0.1:8001 as before. `docker compose ps` shows the three containers
and their health; `docker compose logs -f voice` shows the voice server's log. Stop with
`docker compose --profile app stop`.

## Run Stage 13: the knowledge base

Measure the document search (no database or API key needed). It prints the comparison of
keyword, meaning and hybrid search and saves `labs/13_knowledge/results.md`:

```powershell
.venv\Scripts\python labs\13_knowledge\eval_retrieval.py
```

Or ask the API directly (with the clinic API running): http://127.0.0.1:8000/knowledge/search?q=Do%20I%20need%20to%20fast

## Run Stage 14: a public link to the demo

One command gives the demo a public `https://` link that anyone can open, while this laptop
is on. You need Docker Desktop running and one more line in `.env`, the code people must type
before they can call (so strangers can't use up the Groq free quota):
`DEMO_ACCESS_CODE=<a code you choose>`

```powershell
.venv\Scripts\python deploy\go_live.py
```

It prints the link (a new random `trycloudflare.com` address each time). Share it with your
access code. Stop it with `docker compose stop demo tunnel`.

How it works (`docker-compose.yml`, the `live` profile):
- **`demo`** is the whole app in one container (`deploy/Dockerfile`): its own database with
  fresh sample data on every start, the clinic API, and the voice server. It has no open port,
  so nothing on the laptop or the Wi-Fi can reach it directly.
- **`tunnel`** is Cloudflare's free quick tunnel. It connects *out* to Cloudflare, which gives
  it a public https address and passes visitors back down that connection. There's no account
  and no router setup, and https comes free (browsers only allow the microphone on https).

The same container can run on Hugging Face Spaces, which needs a PRO account for Docker
Spaces: see `deploy/huggingface/publish.py`.

## Run the tests

The database tests need the database running (`docker compose up -d`); otherwise they're skipped.

```powershell
.venv\Scripts\python -m pytest
```

## Project layout

- `voicebot/`: the voice bot, growing stage by stage
- `clinic/`: the appointment system and its web API
- `db/migrations/`: the database's tables and rules, one numbered change at a time
- `knowledge/`: the clinic's documents, which the bot answers from (made up, like the patients)
- `labs/`: experiments for each stage
- `tests/`: automatic checks (run with pytest)
- `pyproject.toml`, `requirements.txt`: what the project is and exactly which libraries it needs
- `Dockerfile`, `docker-compose.yml`: the whole system in containers
- `deploy/`: the public demo: one container, its start script, `go_live.py`, and Hugging Face files
- `assets/`: screenshots for this page
