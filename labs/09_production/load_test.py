r"""
Stage 9 lab: a load test. Many pretend callers use the clinic API at the same moment.

To the clinic API, one phone call is a handful of requests:
    start call -> verify -> list doctors -> free times -> book -> my appointments -> end call
This script plays that whole call for 1 caller, then 10, 25, 50 and 100 callers AT ONCE,
and measures:
  - how long each request took: the typical one (p50), the slowest 5% (p95), the slowest
  - whether anything BROKE: server errors (5xx), timeouts, refused connections
  - "409 slot taken": two callers grabbed the same time. One must lose, politely, and
    pick another time. That's the system working, not failing.
  - afterwards, straight from the database: any double bookings? (Must be 0, always.)

These callers never pause to talk, so this is a STRESS test: each one fires its next
request the instant the last one answers. A real caller talks for a minute or more between
requests, so 100 real calls are far gentler than 100 of these. Use --think to add pauses.

It never touches real data. It builds a throwaway database called clinic_load and starts
its OWN copy of the clinic API on port 8002, pointed at that database.

How to run (only the database needs to be running):
    .venv\Scripts\python labs\09_production\load_test.py
    .venv\Scripts\python labs\09_production\load_test.py --callers 1 50 200
    .venv\Scripts\python labs\09_production\load_test.py --think 0.5
"""

import argparse
import asyncio
import os
import random
import subprocess
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import httpx
import numpy as np

from clinic.db import clinic_timezone, connect, recreate_database
from clinic.seed import seed

DB_NAME = "clinic_load"
PORT = 8002
API = f"http://127.0.0.1:{PORT}"
DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
BIRTHDAY = date(1990, 1, 1)  # every pretend caller shares it; their last names differ
STEPS = ["start call", "verify", "doctors", "free times", "book", "my appointments", "end call"]


@dataclass
class Results:
    """What one round of callers measured."""
    seconds: dict[str, list[float]] = field(default_factory=lambda: defaultdict(list))  # per step
    calls_done: int = 0
    booked: int = 0
    slot_taken: int = 0                              # 409s: lost a race for a time (expected)
    broken: list[str] = field(default_factory=list)  # things that should NEVER happen

    def all_seconds(self) -> list[float]:
        return [s for step in self.seconds.values() for s in step]


class Caller:
    """One pretend caller. call() plays a whole phone call against the API."""

    def __init__(self, http: httpx.AsyncClient, number: int, days: list[date], results: Results, think: float):
        self.http, self.number, self.days, self.results, self.think = http, number, days, results, think
        self.headers: dict[str, str] = {}

    async def request(self, step: str, method: str, path: str, **kwargs) -> httpx.Response:
        """Send one request and time it. A 5xx means the SERVER broke, which is never OK."""
        if self.think:
            await asyncio.sleep(random.uniform(0, self.think))  # the caller is talking
        start = time.perf_counter()
        response = await self.http.request(method, path, headers=self.headers, **kwargs)
        self.results.seconds[step].append(time.perf_counter() - start)
        if response.status_code >= 500:
            raise RuntimeError(f"{step}: server error {response.status_code}")
        return response

    async def call(self) -> None:
        token = (await self.request("start call", "POST", "/calls")).json()["call_token"]
        self.headers = {"X-Call-Token": token}

        me = {"first_name": "Load", "last_name": f"Caller{self.number}", "date_of_birth": BIRTHDAY.isoformat()}
        if not (await self.request("verify", "POST", "/calls/verify", json=me)).json()["verified"]:
            raise RuntimeError("verify: the caller's real details were refused")

        doctors = (await self.request("doctors", "GET", "/doctors")).json()
        booked_id = await self.book(doctors)

        mine = (await self.request("my appointments", "GET", "/me/appointments")).json()
        if booked_id and booked_id not in {a["id"] for a in mine}:
            raise RuntimeError("my appointments: the booking that just succeeded is missing")

        await self.request("end call", "POST", "/calls/end")

    async def book(self, doctors: list[dict]) -> int | None:
        """
        Pick a doctor and a day, then grab one of the first few free times. Most people
        want the earliest times, so callers collide. If another caller got there first
        (409), look again and grab another, as a person would.
        """
        doctor = random.choice(doctors)
        day = random.choice([d for d in self.days if DAY_NAMES[d.weekday()] in doctor["working_days"]])
        for _attempt in range(5):
            free = (await self.request("free times", "GET", f"/doctors/{doctor['id']}/availability",
                                       params={"day": day.isoformat()})).json()["starts"]
            if not free:
                return None  # that day filled up
            wanted = {"doctor_id": doctor["id"], "start": random.choice(free[:3]), "reason": "Load test"}
            response = await self.request("book", "POST", "/me/appointments", json=wanted)
            if response.status_code == 201:
                self.results.booked += 1
                return response.json()["id"]
            if response.status_code != 409:
                raise RuntimeError(f"book: unexpected {response.status_code} {response.text[:100]}")
            self.results.slot_taken += 1
        return None


# ---- Setting up and running ---------------------------------------------------

def prepare_database(how_many_callers: int) -> list[date]:
    """A fresh clinic_load database: the sample clinic plus one patient per pretend caller."""
    recreate_database(DB_NAME)
    with connect(DB_NAME) as conn:
        seed(conn)
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO patients (first_name, last_name, date_of_birth, phone) VALUES (%s, %s, %s, %s)",
                [("Load", f"Caller{n}", BIRTHDAY, f"555-{n:04d}") for n in range(1, how_many_callers + 1)],
            )
        today = datetime.now(clinic_timezone(conn)).date()
    return [today + timedelta(days=n) for n in range(1, 15)]  # the next two weeks, from tomorrow


def start_api() -> subprocess.Popen:
    """Start a separate copy of the clinic API that uses the throwaway database."""
    env = {**os.environ, "POSTGRES_DB": DB_NAME}  # beats the line in .env (load_dotenv never overrides)
    server = subprocess.Popen([sys.executable, "-m", "uvicorn", "clinic.api:app",
                               "--port", str(PORT), "--log-level", "warning"], env=env)
    for _ in range(150):
        if server.poll() is not None:
            raise SystemExit("The test copy of the API failed to start (see the error above).")
        try:
            if httpx.get(f"{API}/health", timeout=1).status_code == 200:
                return server
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    server.terminate()
    raise SystemExit(f"The test copy of the API didn't answer on port {PORT}.")


async def run_round(callers: int, first_number: int, days: list[date], think: float) -> tuple[Results, float]:
    """All the callers start at the same instant. Returns what they measured and how long it took."""
    results = Results()
    limits = httpx.Limits(max_connections=callers, max_keepalive_connections=callers)
    async with httpx.AsyncClient(base_url=API, limits=limits, timeout=60) as http:
        group = [Caller(http, first_number + n, days, results, think) for n in range(callers)]
        start = time.perf_counter()
        outcomes = await asyncio.gather(*(c.call() for c in group), return_exceptions=True)
        elapsed = time.perf_counter() - start
    for outcome in outcomes:
        if isinstance(outcome, BaseException):
            results.broken.append(f"{type(outcome).__name__}: {outcome}")
        else:
            results.calls_done += 1
    return results, elapsed


def check_database() -> tuple[list[str], int]:
    """The real proof: ask the database itself whether anything is wrong."""
    with connect(DB_NAME) as conn:
        double_booked = conn.execute("""
            SELECT count(*) FROM appointments a JOIN appointments b
              ON a.id < b.id AND a.during && b.during
             AND (a.doctor_id = b.doctor_id OR a.patient_id = b.patient_id)
             WHERE a.status = 'booked' AND b.status = 'booked'""").fetchone()[0]
        booked = conn.execute("SELECT count(*) FROM appointments WHERE reason = 'Load test'").fetchone()[0]
        still_open = conn.execute("SELECT count(*) FROM calls WHERE ended_at IS NULL").fetchone()[0]
        audited = conn.execute("SELECT count(*) FROM audit_log").fetchone()[0]
    return [f"Double bookings (doctor or patient) : {double_booked}   <- must be 0",
            f"Load-test bookings in the database  : {booked}",
            f"Calls never ended                   : {still_open}",
            f"Audit log entries written           : {audited}"], booked


def ms(seconds: float) -> str:
    return f"{seconds * 1000:7.0f} ms"


def main() -> None:
    parser = argparse.ArgumentParser(description="Load test the clinic API with many callers at once.")
    parser.add_argument("--callers", type=int, nargs="+", default=[1, 10, 25, 50, 100],
                        help="how many callers at once, one round per number")
    parser.add_argument("--think", type=float, default=0.0,
                        help="pause up to this many seconds before each request (0 = stress test)")
    args = parser.parse_args()

    print(f"Preparing the throwaway database '{DB_NAME}'...")
    days = prepare_database(sum(args.callers))
    server = start_api()
    print(f"Test API running on port {PORT}.\n")

    rounds = []
    try:
        print(f"{'callers':>7} {'finished':>9} {'time':>8} {'req/s':>7} {'typical (p50)':>14} "
              f"{'slowest 5%':>11} {'slowest':>10} {'booked':>7} {'409s':>5} {'broken':>7}")
        first_number = 1
        for callers in args.callers:
            results, elapsed = asyncio.run(run_round(callers, first_number, days, args.think))
            first_number += callers
            rounds.append((callers, results))
            every = results.all_seconds()
            print(f"{callers:>7} {results.calls_done:>5}/{callers:<3} {elapsed:>7.2f}s {len(every) / elapsed:>7.0f} "
                  f"{ms(np.percentile(every, 50)):>14} {ms(np.percentile(every, 95)):>11} {ms(max(every)):>10} "
                  f"{results.booked:>7} {results.slot_taken:>5} {len(results.broken):>7}")
    finally:
        server.terminate()
        server.wait()

    callers, biggest = rounds[-1]
    print(f"\nStep by step, in the biggest round ({callers} callers at once):")
    print(f"  {'step':<16} {'requests':>8} {'typical (p50)':>14} {'slowest 5%':>11} {'slowest':>10}")
    for step in STEPS:
        times = biggest.seconds.get(step)
        if times:
            print(f"  {step:<16} {len(times):>8} {ms(np.percentile(times, 50)):>14} "
                  f"{ms(np.percentile(times, 95)):>11} {ms(max(times)):>10}")

    broken = [problem for _, results in rounds for problem in results.broken]
    if broken:
        print(f"\nBROKEN ({len(broken)}), first few:")
        for problem in broken[:5]:
            print("  -", problem)

    print("\nChecking the database itself:")
    lines, booked_in_db = check_database()
    for line in lines:
        print("  " + line)
    reported = sum(results.booked for _, results in rounds)
    match = "matches" if booked_in_db == reported else "DOES NOT MATCH"
    print(f"  Bookings the API said succeeded     : {reported}  ({match} the database)")


if __name__ == "__main__":
    main()
