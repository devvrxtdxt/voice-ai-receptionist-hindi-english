"""
Appointment slot rules, in plain Python (no database), so they're easy to test.

- Appointments are 30 minutes long, starting at the doctor's start time and
  every 30 minutes after (10:00, 10:30, 11:00...).
- Only on the doctor's working days, inside their hours, in CLINIC time.
- Not in the past, and with at least 30 minutes' notice.

The database checks working hours and overlaps again (002_working_hours.sql and
the EXCLUDE rule). This file is for friendly answers and for listing free
slots; the database is the final guard.
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

SLOT = timedelta(minutes=30)
MIN_NOTICE = timedelta(minutes=30)


@dataclass(frozen=True)
class Doctor:
    id: int
    name: str
    specialty: str
    working_days: tuple[int, ...]  # 1 = Monday ... 7 = Sunday
    day_start: time                # clinic time
    day_end: time


class SlotError(ValueError):
    """This time can't be booked. The message says why, in words a caller understands."""


def clock(t: time | datetime) -> str:
    """time(14, 30) -> "2:30 PM"."""
    return t.strftime("%I:%M %p").lstrip("0")


def spoken_when(start: datetime) -> str:
    """A clinic-time datetime -> "Monday, December 28th at 10:00 AM" (ready to say out loud)."""
    day = start.day
    suffix = "th" if 11 <= day % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    return f"{start:%A, %B} {day}{suffix} at {clock(start)}"


def day_slots(doctor: Doctor, day: date, tz: ZoneInfo) -> list[datetime]:
    """Every 30-minute slot on this day, in clinic time (empty if the doctor is off)."""
    if day.isoweekday() not in doctor.working_days:
        return []
    slot = datetime.combine(day, doctor.day_start, tzinfo=tz)
    day_end = datetime.combine(day, doctor.day_end, tzinfo=tz)
    slots = []
    while slot + SLOT <= day_end:
        slots.append(slot)
        slot += SLOT
    return slots


def overlaps(start: datetime, end: datetime, other_start: datetime, other_end: datetime) -> bool:
    """Two time ranges overlap if each one starts before the other ends."""
    return start < other_end and other_start < end


def free_slots(doctor: Doctor, day: date, tz: ZoneInfo,
               booked: list[tuple[datetime, datetime]], now: datetime) -> list[datetime]:
    """Slots on this day that nobody has booked and that aren't too soon."""
    earliest = now + MIN_NOTICE
    return [
        slot for slot in day_slots(doctor, day, tz)
        if slot >= earliest and not any(overlaps(slot, slot + SLOT, b_start, b_end) for b_start, b_end in booked)
    ]


def check_slot(doctor: Doctor, start: datetime, tz: ZoneInfo, now: datetime) -> datetime:
    """
    Make sure `start` is a bookable slot for this doctor. A time without a time
    zone is taken as clinic time. Returns the start in clinic time, or raises
    SlotError with the reason.
    """
    local = (start.replace(tzinfo=tz) if start.tzinfo is None else start).astimezone(tz)

    if local < now + MIN_NOTICE:
        raise SlotError("That time has passed or is too soon. Appointments need at least 30 minutes' notice.")
    if local.isoweekday() not in doctor.working_days:
        raise SlotError(f"{doctor.name} doesn't work on {local:%A}s.")
    if local not in day_slots(doctor, local.date(), tz):
        first = datetime.combine(local.date(), doctor.day_start, tzinfo=tz)
        if (local - first) % SLOT:
            raise SlotError(f"Appointments start every 30 minutes from {clock(doctor.day_start)}.")
        raise SlotError(f"{doctor.name} sees patients from {clock(doctor.day_start)} to {clock(doctor.day_end)}.")
    return local
