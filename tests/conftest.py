"""
Shared test setup ("fixtures"). pytest finds this file automatically.

Database tests use their OWN database, clinic_test, rebuilt from the migrations
at the start of every test run. Your real clinic data is never touched.
If the database isn't running, those tests are skipped with a message.
"""

import os
from datetime import date, datetime, time, timedelta

import psycopg
import pytest

from clinic.db import clinic_timezone, connect, recreate_database

TEST_DB = "clinic_test"

# The API normally loads the clinic's knowledge base (an AI model) in the background when it
# starts. Tests start the API many times and use a small fake instead (test_knowledge.py).
os.environ.setdefault("KNOWLEDGE_WARMUP", "0")


@pytest.fixture(scope="session")
def test_db() -> str:
    """Create a fresh, empty clinic_test database once per test run."""
    try:
        recreate_database(TEST_DB)
    except psycopg.OperationalError:
        pytest.skip("The database isn't running. Start it with: docker compose up -d")
    return TEST_DB


@pytest.fixture
def db(test_db):
    """
    A connection to the test database, with known doctors and patients and no
    appointments. Every test starts from this same state.
    """
    with connect(test_db) as conn:
        conn.autocommit = True
        conn.execute("TRUNCATE appointments, patients, doctors RESTART IDENTITY CASCADE")
        conn.execute("""INSERT INTO doctors (name, specialty, working_days, day_start, day_end) VALUES
            ('Dr. Test Weekday', 'General Practice', '{1,2,3,4,5}', '09:00', '17:00'),   -- id 1
            ('Dr. Test Monday', 'Dermatology', '{1}', '10:00', '12:00')                  -- id 2
        """)
        conn.execute("""INSERT INTO patients (first_name, last_name, date_of_birth, phone) VALUES
            ('Test', 'One', '1980-01-01', '555-0001'),                                   -- id 1
            ('Test', 'Two', '1990-02-02', '555-0002')                                    -- id 2
        """)
        yield conn


@pytest.fixture
def monday(db) -> date:
    """A Monday at least a week from now, so 'too soon' rules never get in the way."""
    today = datetime.now(clinic_timezone(db)).date()
    return today + timedelta(days=7 + (7 - today.weekday()) % 7)


@pytest.fixture
def at(db, monday):
    """at(10, 30) -> next test Monday at 10:30 in clinic time. at(10, 0, day=1) -> Tuesday."""
    tz = clinic_timezone(db)
    return lambda hour, minute=0, day=0: datetime.combine(monday + timedelta(days=day), time(hour, minute), tzinfo=tz)
