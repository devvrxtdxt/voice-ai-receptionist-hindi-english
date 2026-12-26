# Stage 9: Production

**Goal:** find out how the system behaves when many people use it at once, fix what
breaks, and package it so it runs the same way on any machine.

**What I built**
- `pyproject.toml` and a pinned `requirements.txt`: the project installs like a real
  package, so the 14 `sys.path` lines in the labs are gone
- `labs/09_production/load_test.py`: 1 to 200 callers using the clinic API **at the same moment**
- A fix for the **deadlock** that load test found (`get_conn` in `clinic/api.py`), plus a test
  that would catch it coming back
- `labs/09_production/many_calls.py`: several **voice** calls at once, with each caller's
  wait split into ears, brain and mouth
- `voicebot/server.py`: a call limit (`MAX_CALLS`, "all our lines are busy"), call logs and
  a `/health` endpoint
- `Dockerfile`, `.dockerignore` and the `app` profile in `docker-compose.yml`: all three
  services in containers

---

## 1. Making the project installable

Until now every lab script began with `sys.path.insert(...)`, so Python could find
`voicebot` and `clinic`. That's a workaround. The proper fix is to describe the project in
a **`pyproject.toml`** and install it:

```powershell
.venv\Scripts\python -m pip install -e ".[mic,dev]"
```

- **`-e` (editable):** Python uses the files where they are, so edits apply at once.
- **Extras:** `[mic]` adds the microphone library and `[dev]` adds pytest. A server needs
  neither, so the Docker image skips them.
- **One list of libraries:** `pyproject.toml` reads `requirements.txt`, and so does the
  Dockerfile. The two can never disagree.
- **Pinned versions (`==`):** exactly the versions every test passed with. A build today and
  a build next year install the same thing (a **reproducible build**). Upgrading is a
  deliberate act: change a number, run the tests.

**A hidden dependency, found while doing this:** `voicebot/audio.py` imported `sounddevice`
at the top, and the voice server imported it indirectly. A server, and a Docker container,
has no sound card, so the import would crash it. Now it's imported only inside the
functions that actually record or play (`sound_card()`), and I checked that the server
starts with the library blocked.

## 2. Load testing: what it answers

A unit test asks "is this correct?". A load test asks "is it **still** correct, and how
slow does it get, when many people use it **at once**?". Different bugs live there: race
conditions, exhausted pools, deadlocks.

`load_test.py` plays a complete call the way the voice bot makes it (start call, verify,
doctors, free times, book, my appointments, end call) for 1, 10, 25, 50, 100 and 200 callers
at once, using `asyncio` and `httpx` so one script can be 200 callers.

Things I learned to measure properly:
- **Percentiles, not averages.** p50 (median) is the typical request; p95 is the slowest
  5%. An average hides the unlucky callers, and those are the ones who hang up.
- **Expected failures vs real failures.** A `409 slot taken` means two callers wanted the
  same time and the database let exactly one win. That's the system working. A `5xx` or a
  timeout means the **server** broke. That's never OK.
- **Check the database afterwards.** The API saying "booked" isn't proof. The script asks
  Postgres itself: any overlapping appointments? Do the bookings match what the API reported?
- **Stress test vs load test.** These callers fire the next request the instant the last
  one answers (no "think time"), so it's a **stress** test, much harsher than real traffic.
  A real caller talks for a minute between requests. `--think 0.5` adds pauses.
- **Never on real data.** It builds a throwaway database (`clinic_load`) and starts its own
  copy of the API on port 8002, pointed at that database through an environment variable.

## 3. The deadlock the load test found

First run:

| Callers at once | Finished | Slowest request |
|---|---|---|
| 1, 10, 25 | all | under 1 s |
| 50 | **10 of 50** | 30.7 s |
| 100 | **0 of 100** | 30.6 s |

Double bookings: still 0. The database rules held; the **API** fell over.

**The clue:** the failures took *exactly* 30 seconds. Slow systems give messy times; an
exact number is a **timeout**. The error was psycopg's `PoolTimeout: couldn't get a
connection after 30 sec`.

**What was happening.** The endpoints are plain `def` functions, so FastAPI runs them on a
pool of **40 worker threads**. Each request borrowed a database connection, from a pool of
**10**, inside one of those threads:

```
50 requests arrive together.
  40 of them take all 40 threads; 10 get a connection; 30 sit in their thread, waiting for a connection.
  The 10 with connections now need a thread for their next step (the endpoint itself)...
  ...but all 40 threads are busy waiting for connections, which only those 10 can give back.
Each side waits for the other: a DEADLOCK. Nothing moves until the 30 s timeout fires.
```

**Proving it, one change at a time:**
- 40 callers worked, and so did 45. So it isn't a simple "over 40" rule.
- The same 100 callers: with 10 connections, **0** finished; with 50 connections, 84 finished.
- The rule that fits everything: a deadlock becomes possible once simultaneous requests reach
  **threads + connections** (40 + 10 = 50; 40 + 50 = 90).
- FastAPI's own source code warns about exactly this, but it only protects *returning* a
  connection, not *waiting* for one.

**Why "make the pool bigger" isn't the fix:** it only moves the cliff (from 50 to 90). And
Postgres allows only 100 connections in total.

**The fix: a doorman.** `get_conn` is now `async` and starts with an `asyncio.Semaphore`
the size of the pool. A request waits at the door **in the event loop, holding no thread**.
Only 10 get in at a time, so each one finds a free connection at once, and there are always
threads to spare. If a request waits more than 10 s, it gets a quick **503 "busy, try again"**
instead of hanging. That's **backpressure**: under overload, fail fast and honestly.

After the fix:

| Callers at once | Finished | Typical (p50) | Slowest 5% (p95) | Broken |
|---|---|---|---|---|
| 50 | 50 of 50 | 0.39 s | 2.1 s | 0 |
| 100 | 100 of 100 | 0.56 s | 4.9 s | 0 |
| 200 | 200 of 200 | 1.2 s | 7.8 s | 0 |

0 double bookings, and the API's count matched the database exactly. Under extreme load,
requests now get **slower** (they queue) instead of **failing**.

**Making sure it stays fixed:** `test_many_requests_at_once_do_not_deadlock` sends 60
requests at once to an API with a 2-connection pool. I checked that the test really catches
the bug: a copy of the old code failed 18 of the 60 requests, and the fixed code passes all 60.

**Putting the numbers in context:** the API manages about 80 requests a second at full
stress. A real call makes about 8 requests over 2 to 3 minutes. So the API isn't what limits
how many calls we can take. The voice side is.

## 4. How many voice calls can one laptop take?

`many_calls.py` connects several pretend callers to the real voice server. They all ask the
same question **at the same moment** (the worst case), and each measures its silence:

| Calls at once | Turn + ears | Brain (Groq) | Mouth | Total silence (worst) |
|---|---|---|---|---|
| 1 | 1.5 s | 0.9 s | 0.4 s | **2.8 s** |
| 2 | 2.6 s | 0.8 s | 0.5 s | **3.7 s** |
| 3 | 3.7 s | 0.5 s | 0.6 s | **4.9 s** |

- **The ears add about a second per extra caller.** Every call shares one Whisper on this
  laptop's CPU, so the callers take turns on the processor.
- **The brain and the mouth stay flat.** Groq runs on Groq's computers, and Piper is quick.
- **Nothing crashed.** Before testing, I read the libraries' code: Piper 1.9 already
  locks its non-thread-safe part (espeak), and Whisper safely queues calls from several threads.
- This is the **worst case**. Real callers rarely finish a sentence at the same instant, so
  three real calls usually wait less than this.

## 5. Admission control: "all our lines are busy"

When a system is full, there are two choices: let **everyone** get slower, or turn
**one** person away politely. Real phone lines do the second. `voicebot/server.py` now keeps
a count of active calls. Past `MAX_CALLS` (3, based on the table above), a new caller hears
"All our lines are busy right now. Please try again in a few minutes."

- **Why no lock around the counter?** asyncio only switches between tasks at an `await`, and
  there's no `await` between the check and the `+= 1`. So two calls can't both squeeze in.
- **Tested:** with 4 simultaneous callers, 3 were answered, 1 heard "busy", and the count
  went back to 0 when they hung up.
- **Side benefit:** it also caps how fast anyone can burn through the Groq allowance.
- `MAX_CALLS` is a setting (an environment variable), so a bigger machine can raise it.

**Logging.** Each call gets a short ID, and the log shows when it started, how many lines
were in use and how long it lasted:
```
Call 297e74 started (1/3 lines in use)
Call 262aea refused: all 3 lines busy
Call 297e74 ended after 39 s (0/3 lines in use)
```
`GET /health` reports the same numbers for monitoring tools, and Docker uses it as a health check.

## 6. Docker: the whole system in containers

- **Image:** a sealed box holding Linux, Python, the libraries, the AI models and our code.
  Built from a recipe, the `Dockerfile`.
- **Container:** a running copy of an image. One image here gives two containers: the
  clinic API and the voice server (`docker-compose.yml` picks the program for each).

**The Dockerfile, and why it's in that order.** Docker caches each step ("layer") and rebuilds
only from the first step whose inputs changed. So:
1. `python:3.11-slim`: the same Python as my laptop, in a small Linux.
2. Copy **only** `requirements.txt`, then install the libraries. This is slow, but it's reused
   from the cache until the list changes.
3. Switch to an ordinary user, `app`, not root. If someone ever broke into the app, they'd
   have almost no rights.
4. Download the AI models **at build time**. The image is complete: it starts without
   internet, and every container runs exactly the same models. `HF_HUB_OFFLINE=1` stops
   any download attempt at run time.
5. Copy our code **last**, because it changes most often. A rebuild after a code edit takes seconds.

**`.dockerignore`:** keeps `.env` (the secrets) and `.venv` (500 MB of Windows-only
libraries) out of the build entirely.

**`docker-compose.yml` with a profile.** The app services have `profiles: ["app"]`, so a plain
`docker compose up -d` still starts only the database (for working on the code), and
`docker compose --profile app up -d --build` starts everything. Things worth knowing:
- **Containers find each other by service name.** Inside Docker's private network, the
  database is `db` on its normal port 5432 (5433 is only the laptop's side). So the code now
  reads `POSTGRES_HOST`, and the voice server reaches the API at `http://api:8000`.
- **Secrets arrive at start-up:** `env_file: .env` hands them to the container when it starts.
  They're never in the image, which could be shared.
- **Start order with health checks:** the API waits until Postgres is *healthy* (not just
  started), and the voice server waits until the API's `/health` answers.
- **`restart: unless-stopped`:** if a server crashes, Docker starts it again.
- **`--host 0.0.0.0` inside, `127.0.0.1` outside:** inside a container, 127.0.0.1 means "only
  this container", so the server must listen on all addresses. The port is published only to
  the laptop (`127.0.0.1:8001`), which also keeps the browser's microphone allowed (browsers
  allow the mic only on https or 127.0.0.1).
- **The API migrates on start-up:** `migrate` and `seed` run first (both safe to repeat),
  then the server.

**Results:**
- First build: about 3.5 minutes (libraries 134 s, models 67 s). The image is 971 MB,
  including 142 MB for Whisper and 61 MB for the Piper voice.
- **Rebuild after a code change: 4 seconds.** Libraries and models came from the cache;
  only our code was copied again. That's the payoff of the step order.
- `docker compose --profile app up -d`: all three containers **healthy within 26 seconds**.
- Checked inside the image: it runs as user `app`, there's no `.env`, and offline mode is on.
- The Stage 8 fake caller against the containers: verified John Doe, listed his
  appointments, noticed the interruption in 0.35 s and stopped talking 0.33 s after the cut-in,
  with a 4.3 s wait when tools ran. That's the same as running directly on the laptop, so
  Docker adds no noticeable delay.

**A small bug found along the way:** the LLM wrote "twenty‑eighth" with a *non-breaking*
hyphen (`\u2011`). Piper paused in the middle of the word, and the fake caller crashed trying
to print it to the Windows console. `prepare_for_speech` now turns look-alike hyphens and
no-break spaces into plain ones (with a test), and the fake caller prints in UTF-8.

## What I'd add before real production

- **More capacity:** a GPU or a faster speech-to-text for the ears, then several voice
  servers behind a load balancer, each with its own `MAX_CALLS`. Each call is one WebSocket,
  so any server can take any new call.
- **More API workers:** `uvicorn --workers 4` gives four processes. Each has its own pool, so
  total connections = workers × pool size, which must stay under Postgres's limit of 100.
- **Security:** HTTPS through a reverse proxy, sign-in or rate limits on the voice server
  (anyone who can reach it can spend the Groq allowance), and a secrets manager instead of
  `.env`.
- **Operations:** monitoring of p95 latency and busy refusals, with alerts, database backups,
  and CI to run the tests on every push.
- **A paid LLM plan:** the free plan's per-minute limits would be the next wall.

## How this connects to the original project

| Original project | My version |
|---|---|
| Load test with 15 callers: below the point where a pool deadlock shows up | 1 to 200 callers; found and fixed a deadlock; a regression test |
| `pip install ... \|\| true` in the Dockerfile **silently ignores install failures** | A failed install stops the build |
| Runs as root, with compilers and git in the image | Non-root user, slim image, nothing extra |
| Models download when the container first runs | Models baked in at build time; runs offline |
| Postgres published on all network interfaces (`5432:5432`) | Every port bound to 127.0.0.1 |
| Default password in docker-compose (`change-me-locally`) | No defaults: secrets only from `.env` |
| One container; the voice server's start command missing from the README | Two services from one image, with health checks and start order |

## Code walkthrough

- **`load_test.py`:** `prepare_database` builds `clinic_load` and one patient per caller.
  `start_api` runs uvicorn as a separate process with `POSTGRES_DB=clinic_load` (an
  environment variable beats `.env`). Each `Caller.call()` is one full phone call. `book()`
  retries on 409 like a person would. `check_database` asks Postgres directly for overlaps.
- **`get_conn` (clinic/api.py):** semaphore (wait without a thread, with a 503 after 10 s),
  then `getconn` in a thread, `yield`, then `putconn` in a thread and release the semaphore,
  each in a `finally` so nothing leaks, even on errors.
- **`many_calls.py`:** a `StartLine` makes every caller speak at the same moment (a refused
  or failed caller leaves the line so the others don't wait forever). Times come from the
  server's own events: `user` (heard), `bot` (reply ready), then the first audio bytes.
- **`server.py`:** the `MAX_CALLS` check before anything else, a short call ID for the logs,
  the counter decremented in `finally` so it can never drift, and `/health`.

---

## Interview questions I can answer now

**How did you load test it, and what did you find?**
An asyncio script played full calls for up to 200 simultaneous callers against a separate
copy of the API and a throwaway database. I measured p50/p95 latency, server errors and 409
conflicts, then checked the database for double bookings. It found a deadlock at 50 callers.

**Explain that deadlock.**
FastAPI ran my sync endpoints on 40 threads, and each request waited for one of 10 database
connections inside a thread. With enough requests, every thread was waiting for a connection,
while the requests holding connections needed a thread to finish. That's a cycle, so nothing
moved until the 30 s timeout. The exact 30.0 s failures were the clue.

**Why not just make the connection pool bigger?**
I tested it: 50 connections only moved the cliff from 50 to 90 simultaneous requests, and
Postgres caps total connections. The fix was to wait for a connection asynchronously, at a
semaphore, before taking a thread. Overload now means slower responses, or a fast 503, never a hang.

**What's the difference between p50 and p95, and why use them?**
p50 is the typical request; p95 is the slowest 5%. An average hides the unlucky users, and
they're the ones who hang up.

**What limits how many calls your voice bot can take?**
Speech-to-text on the CPU. Each extra simultaneous speaker added about a second of silence
for everyone, while the LLM and TTS stayed flat. I measured it, set `MAX_CALLS=3`, and
callers past that hear "lines busy". To scale: a GPU or a faster STT, then more voice servers
behind a load balancer.

**What is admission control?**
Refusing new work when you're full, so the people already being served still get good
service. My voice server does it per call, and the API does it per request with the
semaphore and a 503.

**Walk me through your Dockerfile.**
Slim Python base. Install the pinned libraries first, for layer caching. Switch to a
non-root user. Bake the models in at build time and turn on offline mode. Copy the code last.
`.dockerignore` keeps the secrets and the Windows venv out.

**How do secrets get into your containers?**
At start-up, from `env_file: .env`. They're never in the image. In production I'd use a
secrets manager, because anyone who can inspect the container can see its environment.

**How do your containers talk to each other?**
Compose puts them on a private network where service names work as host names: `db:5432`
and `http://api:8000`. Health checks plus `depends_on` start them in the right order.

**What would you do before real production?**
HTTPS, authentication and rate limits on the voice server, monitoring and alerts on p95
latency and busy refusals, database backups, CI, more voice servers and API workers, and a
paid LLM plan.

---

## Experiments to try
1. `load_test.py --think 0.5`: a gentler, more realistic load. Compare the p95.
2. Set `DB_POOL_SIZE=2` before running the load test: no errors, just slower (the doorman queues).
3. Start the voice server with `MAX_CALLS=1`, then call from two browser tabs.
4. Change one line in `voicebot/prompts.py`, rebuild the image, and see which steps say `CACHED`.
5. During a call in Docker, run `docker compose stop api`. What does the bot say? Then start it again.
