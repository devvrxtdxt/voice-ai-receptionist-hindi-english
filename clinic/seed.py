"""
Sample data: made-up doctors, patients and a few appointments in the coming week.

All people here are fictional test data. The appointment dates are worked out
from today, so the sample stays useful whenever you run it.
"""

from datetime import date, datetime, time, timedelta

import psycopg

from clinic.booking import book
from clinic.db import clinic_timezone

DOCTORS = [
    # name, specialty, working days (1 = Monday), start, end (clinic time)
    ("Dr. Rahul Mehta", "General Practice", [1, 2, 3, 4, 5], "09:00", "17:00"),
    ("Dr. Emily Wong", "Dermatology", [1, 3, 5], "10:00", "18:00"),
    ("Dr. Sarah Kim", "Cardiology", [2, 4], "09:00", "13:00"),
    ("Dr. Michael Brown", "General Practice", [1, 2, 3, 4, 5, 6], "08:00", "14:00"),
]

PATIENTS = [
    # first name, last name, date of birth, phone (test identities for checking callers in Stage 7)
    ("John", "Doe", "1985-05-15", "555-0101"),
    ("Jane", "Smith", "1992-08-22", "555-0102"),
    ("Alice", "Johnson", "1978-12-03", "555-0103"),
    ("Ravi", "Kumar", "1990-01-01", "555-0104"),
]


def next_weekday(today: date, isoweekday: int) -> date:
    """The next Monday (1), Tuesday (2)... after today."""
    days_ahead = (isoweekday - today.isoweekday()) % 7 or 7
    return today + timedelta(days=days_ahead)


def seed(conn: psycopg.Connection) -> bool:
    """Add the sample data. Returns False (and does nothing) if it's already there."""
    if conn.execute("SELECT count(*) FROM doctors").fetchone()[0]:
        return False

    with conn.transaction():
        doctor_ids = [
            conn.execute(
                """INSERT INTO doctors (name, specialty, working_days, day_start, day_end)
                   VALUES (%s, %s, %s, %s, %s) RETURNING id""",
                (name, specialty, days, start, end),
            ).fetchone()[0]
            for name, specialty, days, start, end in DOCTORS
        ]
        patient_ids = [
            conn.execute(
                """INSERT INTO patients (first_name, last_name, date_of_birth, phone)
                   VALUES (%s, %s, %s, %s) RETURNING id""",
                patient,
            ).fetchone()[0]
            for patient in PATIENTS
        ]

        tz = clinic_timezone(conn)
        today = datetime.now(tz).date()
        mehta, wong, kim, _brown = doctor_ids
        john, jane, alice, _ravi = patient_ids
        book(conn, mehta, john, datetime.combine(next_weekday(today, 1), time(10, 0), tzinfo=tz), "Annual check-up")
        book(conn, wong, jane, datetime.combine(next_weekday(today, 3), time(11, 30), tzinfo=tz), "Skin rash")
        book(conn, kim, alice, datetime.combine(next_weekday(today, 2), time(9, 30), tzinfo=tz), "Follow-up")
    return True
