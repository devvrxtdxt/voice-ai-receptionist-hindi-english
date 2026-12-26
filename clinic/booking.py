"""
Booking, cancelling and rescheduling: where Python meets the database.

Every function takes a connection in "autocommit" mode and wraps anything that
must happen all-or-nothing in `with conn.transaction():`.

Notice what is NOT here: no "check if the slot is free, then insert" logic to
prevent double-booking. That pattern breaks when two callers book at the same
instant (see labs/06_database/race_condition.py). The database's EXCLUDE rule
does that job, and this code just turns its refusal into a friendly message.
"""

import random
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta

import psycopg
from psycopg import errors

from clinic.db import clinic_timezone
from clinic.scheduling import SLOT, Doctor, SlotError, check_slot, day_slots, free_slots, overlaps


class BookingError(Exception):
    """Something a caller should be told about. `status` is the matching web (HTTP) status code."""

    status = 400


class NotFound(BookingError):
    status = 404


class SlotTaken(BookingError):
    status = 409  # "Conflict"


class InvalidSlot(BookingError):
    status = 422  # "Unprocessable": the request makes sense, but breaks a rule


# Safety net: if the database ever cancels a booking because two transactions
# were waiting on each other ("deadlock"), nothing wrong was saved, so it's safe
# to try again. With the row locks in book() this should be very rare.
RETRY_SAFELY = (errors.DeadlockDetected, errors.SerializationFailure)
ATTEMPTS = 3


@dataclass
class Appointment:
    id: int
    doctor_id: int
    doctor_name: str
    patient_id: int
    start: datetime  # clinic time
    end: datetime
    status: str
    reason: str | None


APPOINTMENT_SELECT = """
    SELECT a.id, a.doctor_id, d.name, a.patient_id, lower(a.during), upper(a.during), a.status, a.reason
    FROM appointments a JOIN doctors d ON d.id = a.doctor_id
"""


def _appointment(conn: psycopg.Connection, row) -> Appointment:
    tz = clinic_timezone(conn)
    id_, doctor_id, doctor_name, patient_id, start, end, status, reason = row
    return Appointment(id_, doctor_id, doctor_name, patient_id, start.astimezone(tz), end.astimezone(tz), status, reason)


def list_doctors(conn: psycopg.Connection) -> list[Doctor]:
    rows = conn.execute(
        "SELECT id, name, specialty, working_days, day_start, day_end FROM doctors ORDER BY id"
    ).fetchall()
    return [Doctor(r[0], r[1], r[2], tuple(r[3]), r[4], r[5]) for r in rows]


def get_doctor(conn: psycopg.Connection, doctor_id: int) -> Doctor:
    for doctor in list_doctors(conn):
        if doctor.id == doctor_id:
            return doctor
    raise NotFound(f"There's no doctor number {doctor_id}.")


def availability(conn: psycopg.Connection, doctor_id: int, day: date, now: datetime | None = None) -> list[datetime]:
    """Free 30-minute slots for this doctor on this day (clinic time)."""
    doctor = get_doctor(conn, doctor_id)
    tz = clinic_timezone(conn)
    now = now or datetime.now(tz)
    if day < now.date():
        # Say so clearly. (Answering "no free times" made one model argue with a caller,
        # after it worked out the wrong year for "Friday, January 1st".)
        raise InvalidSlot(f"That date has already passed. Today is {now:%A, %B} {now.day}, {now.year}.")
    day_start = datetime.combine(day, datetime.min.time(), tzinfo=tz)
    booked = conn.execute(
        """SELECT lower(during), upper(during) FROM appointments
           WHERE doctor_id = %s AND status = 'booked' AND during && tstzrange(%s, %s)""",
        (doctor_id, day_start, day_start + timedelta(days=1)),
    ).fetchall()
    return free_slots(doctor, day, tz, booked, now)


@dataclass
class BoardDay:
    """One doctor's day on the schedule board: each slot's start and its state."""
    day: date
    slots: list[tuple[datetime, str]]  # state: "free", "booked" or "past" ([] = not working)


def schedule_board(conn: psycopg.Connection, days: int = 6,
                   now: datetime | None = None) -> tuple[list[date], dict[Doctor, list[BoardDay]]]:
    """
    The clinic's board for the next few working days, for the call page's live schedule:
    every slot of every doctor, marked free, booked or past. It shows WHEN slots are
    taken but never by WHOM, so it's as public as the availability endpoint.
    """
    tz = clinic_timezone(conn)
    now = now or datetime.now(tz)
    doctors = list_doctors(conn)
    # The next `days` dates on which at least one doctor works (Sundays drop out).
    board_days, day = [], now.date()
    while len(board_days) < days:
        if any(day.isoweekday() in d.working_days for d in doctors):
            board_days.append(day)
        day += timedelta(days=1)

    window_start = datetime.combine(board_days[0], datetime.min.time(), tzinfo=tz)
    window_end = datetime.combine(board_days[-1] + timedelta(days=1), datetime.min.time(), tzinfo=tz)
    booked: dict[int, list[tuple[datetime, datetime]]] = {}
    for doctor_id, start, end in conn.execute(
        """SELECT doctor_id, lower(during), upper(during) FROM appointments
           WHERE status = 'booked' AND during && tstzrange(%s, %s)""", (window_start, window_end)):
        booked.setdefault(doctor_id, []).append((start, end))

    board = {}
    for doctor in doctors:
        taken = booked.get(doctor.id, [])
        board[doctor] = []
        for board_day in board_days:
            free = set(free_slots(doctor, board_day, tz, taken, now))
            slots = []
            for slot in day_slots(doctor, board_day, tz):
                if slot in free:
                    state = "free"
                elif any(overlaps(slot, slot + SLOT, start, end) for start, end in taken):
                    state = "booked"
                else:
                    state = "past"  # too soon to book (or already gone)
                slots.append((slot, state))
            board[doctor].append(BoardDay(board_day, slots))
    return board_days, board


def book(conn: psycopg.Connection, doctor_id: int, patient_id: int, start: datetime,
         reason: str | None = None, now: datetime | None = None) -> Appointment:
    """Book a 30-minute appointment. Raises a BookingError with a friendly message if it can't."""
    doctor = get_doctor(conn, doctor_id)
    tz = clinic_timezone(conn)
    try:
        start = check_slot(doctor, start, tz, now or datetime.now(tz))
    except SlotError as error:
        raise InvalidSlot(str(error)) from error

    try:
        for attempt in range(1, ATTEMPTS + 1):
            try:
                with conn.transaction():
                    # Take this doctor's and patient's "appointment books" off the shelf.
                    # Other bookings for the same doctor wait here, one at a time,
                    # instead of colliding inside the EXCLUDE check. (Without this,
                    # 20 simultaneous bookings caused a storm of deadlocks; see
                    # labs/06_database/race_condition.py.) The EXCLUDE rule is still
                    # what guarantees no double-booking; the locks just make everyone queue.
                    # Always doctor first, then patient: if everyone locks in the same
                    # order, two bookings can never wait on each other in a circle.
                    conn.execute("SELECT 1 FROM doctors WHERE id = %s FOR UPDATE", (doctor_id,))
                    if conn.execute("SELECT 1 FROM patients WHERE id = %s FOR UPDATE", (patient_id,)).fetchone() is None:
                        raise NotFound(f"There's no patient number {patient_id}.")
                    row = conn.execute(
                        """INSERT INTO appointments (doctor_id, patient_id, during, reason)
                           VALUES (%s, %s, tstzrange(%s, %s), %s)
                           RETURNING id""",
                        (doctor_id, patient_id, start, start + SLOT, reason),
                    ).fetchone()
                break
            except RETRY_SAFELY:
                if attempt == ATTEMPTS:
                    raise SlotTaken("That time is in very high demand right now. Could we try another time?")
                time.sleep(random.uniform(0.01, 0.05))  # wait a random moment, so retries don't collide again
    except errors.ExclusionViolation as error:
        # The database refused: this would overlap another booked appointment.
        if error.diag.constraint_name == "no_double_booking_patient":
            raise SlotTaken("You already have another appointment at that time.") from error
        raise SlotTaken("Sorry, that time has just been booked by someone else.") from error
    except errors.CheckViolation as error:
        raise InvalidSlot(error.diag.message_primary) from error  # from the working-hours trigger
    except errors.ForeignKeyViolation as error:
        raise NotFound(f"There's no patient number {patient_id}.") from error
    return get_appointment(conn, row[0])


def get_appointment(conn: psycopg.Connection, appointment_id: int) -> Appointment:
    row = conn.execute(APPOINTMENT_SELECT + " WHERE a.id = %s", (appointment_id,)).fetchone()
    if row is None:
        raise NotFound(f"There's no appointment number {appointment_id}.")
    return _appointment(conn, row)


def patient_appointments(conn: psycopg.Connection, patient_id: int) -> list[Appointment]:
    """A patient's upcoming booked appointments, soonest first."""
    rows = conn.execute(
        APPOINTMENT_SELECT + """ WHERE a.patient_id = %s AND a.status = 'booked' AND upper(a.during) > now()
                                 ORDER BY lower(a.during)""",
        (patient_id,),
    ).fetchall()
    return [_appointment(conn, row) for row in rows]


def cancel(conn: psycopg.Connection, appointment_id: int, patient_id: int) -> Appointment:
    """
    Cancel an appointment. `patient_id` must match its owner, so nobody can cancel
    someone else's appointment by guessing a number. That check is part of the
    SQL itself (WHERE ... AND patient_id = ...), not a separate step.
    """
    row = conn.execute(
        """UPDATE appointments SET status = 'cancelled'
           WHERE id = %s AND patient_id = %s AND status = 'booked'
           RETURNING id""",
        (appointment_id, patient_id),
    ).fetchone()
    if row is None:
        raise NotFound("I couldn't find a booked appointment with that number for this patient.")
    return get_appointment(conn, row[0])


def reschedule(conn: psycopg.Connection, appointment_id: int, patient_id: int, new_start: datetime,
               now: datetime | None = None) -> Appointment:
    """
    Move an appointment to a new time with the same doctor, all-or-nothing: if
    the new time can't be booked, the old appointment stays exactly as it was.
    """
    with conn.transaction():  # everything inside happens together, or not at all
        old = conn.execute(
            """UPDATE appointments SET status = 'cancelled'
               WHERE id = %s AND patient_id = %s AND status = 'booked'
               RETURNING doctor_id, reason""",
            (appointment_id, patient_id),
        ).fetchone()
        if old is None:
            raise NotFound("I couldn't find a booked appointment with that number for this patient.")
        doctor_id, reason = old
        # If this fails, the error leaves the `with` block, which undoes the cancel above.
        return book(conn, doctor_id, patient_id, new_start, reason, now)
