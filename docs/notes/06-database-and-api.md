# Stage 6: The database and the API

**Goal:** a real appointment book for the clinic. It must be **impossible to
double-book**, even when many callers book the same slot at the same instant. It
must respect each doctor's working hours in the clinic's time zone, and give the
voice bot a clean web API to use.

**What I built**
- `docker-compose.yml`: Postgres 16 in a Docker container, reachable only from this laptop
- `db/migrations/001_tables.sql`: doctors, patients, appointments, and the **no-overlap rules**
- `db/migrations/002_working_hours.sql`: a trigger that enforces working hours in clinic time
- `clinic/` (the appointment system, separate from the voice bot):
  - `db.py`: connecting, migrations, the clinic time zone
  - `scheduling.py`: slot rules in plain Python
  - `booking.py`: book, cancel, reschedule, availability
  - `api.py`: the FastAPI web API
  - `seed.py`, `manage.py`: sample data and command-line chores
- `labs/06_database/race_condition.py`: the double-booking race, and the fix
- Tests: `test_scheduling.py`, `test_booking.py`, `test_api.py` on a separate test database (84 tests in total)

---

## 1. Docker in five words: image, container, volume, port

- **Image:** a packaged program (`postgres:16`), downloaded once (~150 MB).
- **Container:** a running copy of an image, `riverside-db`. It used **30 MB** of memory.
- **Volume:** where the data lives (`clinic-data`), so it survives restarts.
- **Port:** `127.0.0.1:5433 -> 5432` connects port 5433 on the laptop to Postgres inside
  the container. `127.0.0.1` means only this laptop can connect, not other devices on
  the Wi-Fi.
- **Healthcheck:** Docker asks Postgres "are you ready?" every 2 seconds.

On Windows, Docker Desktop runs a small Linux virtual machine, and that's what uses the
memory. When you're not working on the project: `docker compose stop`, then quit
Docker Desktop.

**The database password** was randomly generated and appended to `.env` without opening
the file, so neither your Groq key nor the password was ever displayed.

## 2. The tables

| Table | Holds | Notable rules |
|---|---|---|
| `doctors` | name, specialty, working days (1 = Mon ... 7 = Sun), start and end time | `CHECK (day_start < day_end)` |
| `patients` | name, date of birth, phone | (used for identity checks in Stage 7) |
| `appointments` | doctor, patient, **`during`** (a time range), status, reason | foreign keys, the two no-overlap rules |

- **Primary key** (`id SERIAL`): a unique number Postgres gives each row.
- **Foreign key** (`REFERENCES doctors(id)`): an appointment must point at a doctor that exists.
- **`during TSTZRANGE`**: start and end as one value, `[10:00, 10:30)`. The `[` means the
  start is included and the `)` means the end isn't, so back-to-back slots touch without
  overlapping.
- **Cancel = change the status, not delete.** The history stays, and a cancelled slot
  can be booked again because the rules only count `status = 'booked'`.

## 3. Time zones: store UTC, talk in clinic time

- The database stores every time as an exact moment (`TIMESTAMPTZ`, kept in UTC).
- The clinic's zone (`Asia/Kolkata`, UTC+5:30) is defined **once**, in the SQL function
  `clinic_timezone()`. Python reads it from there too, so they can't disagree.
- Working hours, availability and everything said to callers use clinic time.
- **The original project's trigger compared times in UTC**, so "9 to 5" really meant
  2:30 PM to 10:30 PM in India. My test checks that 9:00 AM India time (03:30 UTC) is
  accepted and 8:30 AM is refused.

## 4. The no-double-booking rule

```sql
CONSTRAINT no_double_booking_doctor
    EXCLUDE USING gist (doctor_id WITH =, during WITH &&) WHERE (status = 'booked')
```

In words: "no two **booked** rows may have the same doctor (`=`) **and** overlapping times
(`&&`)". Postgres checks this on every insert and update. It needs the `btree_gist`
extension to mix a plain column (`doctor_id`) with a range. A second rule does the same
for `patient_id`, so a patient can't be in two appointments at once.

**Working hours** are a **trigger** (`002_working_hours.sql`), because a `CHECK` can only
see its own row, and the hours live in the doctors table.

**Both layers:** `scheduling.py` checks slots in Python to give friendly answers and list
free times. The database checks again as the final guard, even against a bug in the Python
or a different program writing to the database.

## 5. The race condition, measured

`race_condition.py`: 20 (then 50) callers book the same doctor's 10:00 slot at the same instant.

| Approach | 20 callers | 50 callers |
|---|---|---|
| **A. Check, then book** ("is it free? then insert") | **20 booked** in 0.03 s | **33 booked** |
| **B. Database rule only** | 1 booked, 19 **cancelled as deadlocks**, **19 s** | 1 booked, **45 s** |
| **C. Rule + lock the doctor's row first** | **1 booked, 19 told "taken", 0.07 s** | 1 booked, 0.16 s |

- **A fails** because every caller checks *before* anyone inserts, so all of them see
  "free". This is a **race condition**, also called "time of check to time of use". It
  happened even with no delay between checking and inserting.
- **B is correct but slow.** Each insert waits to see whether the others' unsaved
  inserts will be kept, and they end up waiting on each other in a circle (a
  **deadlock**). Postgres waits 1 second before checking for one, then cancels a
  transaction, so the 19 losers took about 19 seconds. Retrying made it worse: the
  losers just deadlocked with each other again.
- **C is correct and calm.** `SELECT ... FROM doctors WHERE id = %s FOR UPDATE` locks
  that doctor's row, like taking their appointment book off the shelf. Bookings for that
  doctor queue up, and each gets a clean answer from the EXCLUDE rule. Locks are always
  taken **doctor first, then patient**, so two bookings can never wait on each other in a
  circle.
- **Why not a Python lock?** A lock inside one Python program doesn't help when two copies
  of the server are running, or a different app writes to the database. The database lock
  and rule work for everyone.

## 6. Transactions: all-or-nothing

- A **transaction** groups changes so they all happen, or none do.
- Our connections use "autocommit" (each statement saves on its own), and anything that
  must be all-or-nothing goes in `with conn.transaction():`.
- **Reschedule** = cancel the old slot + book the new one, in one transaction. If the new
  slot is taken, the cancel is undone automatically. A test proves the original
  appointment is still booked afterwards.
- **Ownership is part of the SQL:** `UPDATE ... WHERE id = %s AND patient_id = %s`. You
  can't cancel someone else's appointment by guessing its number.
- **Migrations** run each numbered SQL file once, in order, inside a transaction, and
  record it in `schema_migrations`. Never edit a migration that has run; add a new one.

## 7. The web API (FastAPI)

| Method and address | Does |
|---|---|
| `GET /health` | Is the database reachable? |
| `GET /doctors` | Doctors, days and hours |
| `GET /doctors/{id}/availability?day=2026-12-28` | Free slots, as "10:00 AM" and as full times |
| `POST /appointments` | Book. **201** created, **409** slot taken, **422** breaks a rule, **404** unknown doctor or patient |
| `GET /patients/{id}/appointments` | A patient's upcoming appointments |
| `POST /appointments/{id}/cancel` | Cancel (patient must own it) |
| `POST /appointments/{id}/reschedule` | Move it, all-or-nothing |

- **Pydantic models** (`BookIn`, `AppointmentOut`...) describe what goes in and out.
  FastAPI checks requests against them automatically; a missing field gets a 422 before
  our code even runs.
- Appointments include `when`, for example "Monday, December 28th at 10:00 AM", ready for
  the mouth.
- A **connection pool** keeps a few database connections open and lends one to each request.
- `create_app(dbname)` lets tests run the same app against the test database.
- **`/docs`**: FastAPI builds an interactive page from the code.
- ⚠️ **No identity check yet.** Anyone who can reach the API could read or cancel any
  patient's appointments. That's Stage 7's job; until then it only listens on this laptop.

## 8. Testing with a real database

- Tests use a **separate database**, `clinic_test`, rebuilt from the migrations every run.
  Your real appointments are never touched (I checked after each run).
- Pure rules (`test_scheduling.py`) need no database.
- `test_booking.py` also tests the **database's own rules with raw SQL**, skipping our
  Python checks, to prove the database protects itself.
- The **20-caller test** checks exactly 1 winner, 19 clean refusals, no other errors,
  in under 5 seconds. Run 5 times in a row: about 0.4 s each.

---

## How this connects to the original project

| Original project | My version |
|---|---|
| Same EXCLUDE + btree_gist idea | Same, plus a patient rule, plus **doctor-row locking**, which the original lacks. Under a stampede it would deadlock like approach B |
| Working-hours trigger compares in **UTC** | Compares in clinic time, with one shared time zone function |
| SQLAlchemy (an ORM, which turns Python objects into SQL) | Plain SQL with psycopg, so every query is visible |
| Docker init scripts (run only on a brand-new database) | Numbered migrations that can add changes later |
| "Verified" = this patient was ever verified by **anyone** (an audit log row) | Identity comes in Stage 7, tied to the current call |
| `GET /appointments` lists **every** patient's appointments and names | Per-patient endpoint only (identity checks in Stage 7) |

## Code walkthrough

- **`clinic/db.py`:** `database_url()` builds the address from `.env`; `migrate()` runs new
  migration files; `clinic_timezone()` asks the database for the zone.
- **`clinic/scheduling.py`:** `day_slots()` lists a day's slots; `free_slots()` removes
  booked and too-soon ones; `check_slot()` explains in plain words why a time can't be
  booked; `spoken_when()` formats a time for speech.
- **`clinic/booking.py`:** `book()` checks the slot, then in a transaction locks the doctor
  and patient and inserts. It turns database refusals into `SlotTaken`, `InvalidSlot` or
  `NotFound`, retrying safely after a deadlock. `cancel()` and `reschedule()` check
  ownership inside the SQL.
- **`clinic/api.py`:** `create_app()` opens a connection pool at startup, maps
  `BookingError`s to status codes, and defines the endpoints.

---

## Interview questions I can answer now

**How do you prevent double-booking?**
A Postgres exclusion constraint: no two booked rows can have the same doctor and
overlapping time ranges. The database enforces it on every write, whatever the app does.

**Why not just check whether the slot is free, then insert?**
That's a race condition. In my demo, 20 simultaneous callers all saw "free" and all
booked the same slot.

**Was the constraint alone enough?**
For correctness, yes. Under 20 simultaneous bookings, though, the inserts deadlocked and
took 19 seconds. Locking the doctor's row first, in a fixed lock order, queues them and
gives exactly one winner in 0.07 s.

**Why not use a lock in Python?**
It only protects one process. With two servers, or another app writing to the database,
it does nothing. The database is the one place every writer goes through.

**How do you handle time zones?**
I store UTC timestamps and convert to the clinic's zone, defined once in the database,
for rules and speech. I found the original project checked working hours in UTC by mistake.

**What's a transaction? Give an example.**
All-or-nothing changes. A reschedule cancels the old slot and books the new one together,
so if the new one fails, the old booking is untouched. A test proves it.

**What's a migration?**
A numbered SQL change, applied once, in order, and recorded in the database, so every
copy of the database can be brought to the same state.

**What do 409 and 422 mean in your API?**
409 Conflict: the slot was taken. 422: the request is understood but breaks a rule, like
outside working hours. 404: unknown doctor, patient or appointment.

**How do you test database code?**
Against a real Postgres test database rebuilt each run, including raw-SQL tests of the
constraints and a 20-thread concurrency test.

---

## Experiments to try
1. Start the API and open `http://127.0.0.1:8000/docs`. Book a slot, then book it again.
2. `race_condition.py --callers 50`.
3. Open a database shell, `docker exec -it riverside-db psql -U clinic`, and try to insert an
   overlapping appointment by hand. Watch Postgres refuse it. (`\q` to quit.)
4. Try booking Dr. Sarah Kim on a Monday, or Dr. Wong at 9:00 AM. Read the 422 reasons.
5. `python -m clinic.manage reset --yes` to start fresh. It deletes the sample appointments
   too; they're re-created from today's date.
