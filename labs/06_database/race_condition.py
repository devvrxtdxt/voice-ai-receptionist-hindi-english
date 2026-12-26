r"""
Stage 6 lab: why "check, then book" double-books, and how the database stops it.

20 callers (threads, each with its own database connection) all try to book the
SAME doctor at the SAME 10:00 slot at the SAME instant. Three approaches:

  A. Check, then book: ask "is 10:00 free?" and, if so, insert. Every caller
     checks before anyone has inserted, so they ALL see "free" and ALL book.
  B. Database rule only: just insert, and let the EXCLUDE rule refuse overlaps.
     Correct (only 1 booking), but simultaneous inserts wait on each other in a
     circle ("deadlock"), so Postgres has to cancel them one at a time.
  C. Database rule + lock the doctor: each booking first locks the doctor's row,
     so bookings for that doctor queue up and each gets a clean answer.
     This is what clinic/booking.py does.

It uses its own scratch tables (schema "race_demo"), not the clinic's real
data, and deletes them at the end.

How to run (from the My-Project folder, with the database running):
    .venv\Scripts\python labs\06_database\race_condition.py
    .venv\Scripts\python labs\06_database\race_condition.py --callers 50
"""

import argparse
import threading
import time
from datetime import datetime, timedelta, timezone

from psycopg import errors

from clinic.db import connect

START = datetime(2030, 1, 7, 4, 30, tzinfo=timezone.utc)  # any fixed slot will do
END = START + timedelta(minutes=30)
BOOKED, TAKEN, DEADLOCK = "booked", "told it's taken", "cancelled by a deadlock"

SETUP = """
    DROP SCHEMA IF EXISTS race_demo CASCADE;
    CREATE SCHEMA race_demo;
    CREATE TABLE race_demo.doctors (id INT PRIMARY KEY);
    INSERT INTO race_demo.doctors VALUES (1);
    -- for A: no rule at all
    CREATE TABLE race_demo.naive (id SERIAL PRIMARY KEY, doctor_id INT, during TSTZRANGE);
    -- for B and C: the same table plus the no-overlap rule from 001_tables.sql
    CREATE TABLE race_demo.safe (
        id SERIAL PRIMARY KEY, doctor_id INT, during TSTZRANGE,
        EXCLUDE USING gist (doctor_id WITH =, during WITH &&)
    );
"""
INSERT_SAFE = "INSERT INTO race_demo.safe (doctor_id, during) VALUES (1, tstzrange(%s, %s))"


def check_then_book(conn) -> str:
    """A."""
    taken = conn.execute(
        "SELECT count(*) FROM race_demo.naive WHERE doctor_id = 1 AND during && tstzrange(%s, %s)",
        (START, END),
    ).fetchone()[0]
    if taken:
        return TAKEN
    conn.execute("INSERT INTO race_demo.naive (doctor_id, during) VALUES (1, tstzrange(%s, %s))", (START, END))
    return BOOKED


def rule_only(conn) -> str:
    """B."""
    try:
        conn.execute(INSERT_SAFE, (START, END))
        return BOOKED
    except errors.ExclusionViolation:
        return TAKEN
    except errors.DeadlockDetected:
        return DEADLOCK


def rule_and_lock(conn) -> str:
    """C. Lock the doctor's row, then insert, in one transaction."""
    try:
        with conn.transaction():
            conn.execute("SELECT 1 FROM race_demo.doctors WHERE id = 1 FOR UPDATE")  # wait your turn
            conn.execute(INSERT_SAFE, (START, END))
        return BOOKED
    except errors.ExclusionViolation:
        return TAKEN
    except errors.DeadlockDetected:
        return DEADLOCK


def race(approach, callers: int) -> tuple[list[str], float]:
    """Run `approach` in many threads that all start at the same instant."""
    results: list[str] = []
    start_line = threading.Barrier(callers + 1)

    def caller() -> None:
        with connect() as conn:
            conn.autocommit = True
            start_line.wait()  # everyone starts at the same moment
            results.append(approach(conn))

    threads = [threading.Thread(target=caller) for _ in range(callers)]
    for t in threads:
        t.start()
    start_line.wait()
    began = time.perf_counter()
    for t in threads:
        t.join()
    return results, time.perf_counter() - began


def main() -> None:
    parser = argparse.ArgumentParser(description="Show a double-booking race, and the fix.")
    parser.add_argument("--callers", type=int, default=20, help="how many people book at once (default 20)")
    args = parser.parse_args()

    with connect() as conn:
        conn.autocommit = True
        conn.execute(SETUP)
    try:
        print(f"{args.callers} callers book Doctor 1 at the same 10:00 slot at the same instant.\n")
        for label, approach in [("A. Check, then book", check_then_book),
                                ("B. Database rule only", rule_only),
                                ("C. Rule + lock the doctor", rule_and_lock)]:
            if approach is rule_and_lock:  # start C with an empty table again
                with connect() as conn:
                    conn.autocommit = True
                    conn.execute("TRUNCATE race_demo.safe")
            results, seconds = race(approach, args.callers)
            counts = ", ".join(f"{results.count(kind)} {kind}" for kind in (BOOKED, TAKEN, DEADLOCK) if kind in results)
            print(f"{label:<27} {seconds:5.2f} s   {counts}")
        print("\nOnly 1 should be booked. A double-books; B is correct but slow and messy; C is correct and calm.")
    finally:
        with connect() as conn:
            conn.autocommit = True
            conn.execute("DROP SCHEMA race_demo CASCADE")


if __name__ == "__main__":
    main()
