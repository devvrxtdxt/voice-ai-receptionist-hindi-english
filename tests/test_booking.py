"""
Booking against a real Postgres test database (clinic_test), including the
database's own rules and many callers booking at the same instant.
"""

import threading
import time
from datetime import timedelta, timezone

import pytest
from psycopg import errors

from clinic import booking
from clinic.db import connect


def test_booking_returns_the_appointment_in_clinic_time(db, at):
    appt = booking.book(db, doctor_id=1, patient_id=1, start=at(10), reason="Check-up")
    assert (appt.start, appt.end, appt.status, appt.doctor_name) == (at(10), at(10, 30), "booked", "Dr. Test Weekday")


def test_the_same_slot_cannot_be_booked_twice(db, at):
    booking.book(db, 1, 1, at(10))
    with pytest.raises(booking.SlotTaken, match="just been booked"):
        booking.book(db, 1, 2, at(10))


def test_back_to_back_slots_are_fine(db, at):
    booking.book(db, 1, 1, at(10))
    booking.book(db, 1, 2, at(10, 30))  # touches 10:30 but doesn't overlap: [10:00, 10:30) and [10:30, 11:00)


def test_a_patient_cannot_be_in_two_appointments_at_once(db, at):
    booking.book(db, 1, 1, at(10))
    with pytest.raises(booking.SlotTaken, match="You already have"):
        booking.book(db, 2, 1, at(10))  # different doctor, same patient, same time


def test_unknown_patient(db, at):
    with pytest.raises(booking.NotFound, match="no patient number 99"):
        booking.book(db, 1, 99, at(10))


def test_availability_leaves_out_booked_slots(db, at, monday):
    booking.book(db, 2, 1, at(10))  # Dr. Test Monday works 10:00-12:00
    assert booking.availability(db, 2, monday) == [at(10, 30), at(11), at(11, 30)]


def test_cancelling_frees_the_slot(db, at):
    appt = booking.book(db, 1, 1, at(10))
    assert booking.cancel(db, appt.id, patient_id=1).status == "cancelled"
    booking.book(db, 1, 2, at(10))  # someone else can now take it


def test_you_cannot_cancel_someone_elses_appointment(db, at):
    appt = booking.book(db, 1, 1, at(10))
    with pytest.raises(booking.NotFound):
        booking.cancel(db, appt.id, patient_id=2)
    assert booking.get_appointment(db, appt.id).status == "booked"


def test_reschedule_moves_the_appointment(db, at):
    old = booking.book(db, 1, 1, at(10), reason="Check-up")
    new = booking.reschedule(db, old.id, patient_id=1, new_start=at(14))
    assert (new.start, new.reason) == (at(14), "Check-up")
    assert booking.get_appointment(db, old.id).status == "cancelled"


def test_a_failed_reschedule_changes_nothing(db, at):
    mine = booking.book(db, 1, 1, at(10))
    booking.book(db, 1, 2, at(14))  # someone else has 2:00 PM
    with pytest.raises(booking.SlotTaken):
        booking.reschedule(db, mine.id, patient_id=1, new_start=at(14))
    # All-or-nothing: the original appointment is still booked.
    assert booking.get_appointment(db, mine.id).status == "booked"


# ---- The database's own rules (even if Python code forgot to check) -------------

INSERT = "INSERT INTO appointments (doctor_id, patient_id, during) VALUES (%s, %s, tstzrange(%s, %s))"


def test_database_refuses_overlaps_even_without_our_python_checks(db, at):
    db.execute(INSERT, (1, 1, at(10), at(10, 30)))
    with pytest.raises(errors.ExclusionViolation):
        db.execute(INSERT, (1, 2, at(10, 15), at(10, 45)))  # overlaps by 15 minutes


def test_database_checks_working_hours_in_clinic_time(db, at):
    # 9:00 AM in India is 03:30 in UTC. The trigger must accept it...
    start_utc = at(9).astimezone(timezone.utc)
    db.execute(INSERT, (1, 1, start_utc, start_utc + timedelta(minutes=30)))
    # ...and refuse 8:30 AM India time.
    with pytest.raises(errors.CheckViolation, match="works from 9:00 AM to 5:00 PM"):
        db.execute(INSERT, (1, 2, at(8, 30), at(9)))
    with pytest.raises(errors.CheckViolation, match="does not work on Saturdays"):
        db.execute(INSERT, (1, 2, at(10, day=5), at(10, 30, day=5)))


# ---- Many callers at the same instant -------------------------------------------

def test_twenty_simultaneous_bookings_give_exactly_one_winner(db, at, test_db):
    for n in range(3, 21):  # 18 more patients, so all 20 callers are different people
        db.execute("INSERT INTO patients (first_name, last_name, date_of_birth, phone) VALUES (%s, 'P', '2000-01-01', '0')",
                   (f"P{n}",))
    outcomes: list[str] = []
    start_line = threading.Barrier(20)

    def caller(patient_id: int) -> None:
        with connect(test_db) as conn:
            conn.autocommit = True
            start_line.wait()  # all 20 go at the same moment
            try:
                booking.book(conn, 1, patient_id, at(10))
                outcomes.append("booked")
            except booking.SlotTaken:
                outcomes.append("taken")
            except Exception as error:  # anything else is a bug
                outcomes.append(f"ERROR {type(error).__name__}")

    began = time.perf_counter()
    threads = [threading.Thread(target=caller, args=(pid,)) for pid in range(1, 21)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sorted(outcomes) == ["booked"] + ["taken"] * 19
    assert time.perf_counter() - began < 5, "bookings should queue quickly, not wait on deadlocks"
    assert db.execute("SELECT count(*) FROM appointments WHERE status = 'booked'").fetchone()[0] == 1


def test_schedule_board_marks_free_booked_and_past(db, monday, at):
    """The call page's live schedule: every slot's state, and never who booked it."""
    booking.book(db, 1, 1, at(11, 0))
    days, board = booking.schedule_board(db, days=3, now=at(10, 15))  # pretend it's Monday 10:15

    assert days == [monday, monday + timedelta(days=1), monday + timedelta(days=2)]
    weekday_doctor, monday_doctor = board
    states = {start.strftime("%H:%M"): state for start, state in board[weekday_doctor][0].slots}
    assert states["10:30"] == "past"     # less than 30 minutes' notice
    assert states["11:00"] == "booked"
    assert states["11:30"] == "free"
    assert len(states) == 16             # 9:00 to 17:00 in 30-minute slots
    assert board[monday_doctor][1].slots == []  # doesn't work on Tuesdays
