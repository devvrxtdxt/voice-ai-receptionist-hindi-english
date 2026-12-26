"""Slot rules in clinic/scheduling.py: pure Python, no database needed."""

from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

import pytest

from clinic.scheduling import Doctor, SlotError, check_slot, clock, day_slots, free_slots, spoken_when

TZ = ZoneInfo("Asia/Kolkata")
DOC = Doctor(1, "Dr. Test", "General Practice", (1, 2, 3, 4, 5), time(9, 0), time(17, 0))
MONDAY = date(2030, 1, 7)
SATURDAY = date(2030, 1, 12)
NOW = datetime(2030, 1, 1, 9, 0, tzinfo=TZ)  # well before MONDAY


def at(hour: int, minute: int = 0, day: date = MONDAY) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=TZ)


def test_a_working_day_has_16_half_hour_slots():
    slots = day_slots(DOC, MONDAY, TZ)
    assert len(slots) == 16
    assert (slots[0], slots[-1]) == (at(9), at(16, 30))  # the last one ends at 5:00 PM


def test_no_slots_on_a_day_off():
    assert day_slots(DOC, SATURDAY, TZ) == []


def test_free_slots_skip_booked_times():
    booked = [(at(10), at(10, 30))]
    free = free_slots(DOC, MONDAY, TZ, booked, NOW)
    assert at(10) not in free and at(9, 30) in free and at(10, 30) in free


def test_free_slots_skip_times_that_are_too_soon():
    free = free_slots(DOC, MONDAY, TZ, [], now=at(10))  # it's 10:00 now: 10:00 and 10:30 are too soon
    assert free[0] == at(10, 30)


@pytest.mark.parametrize("start, reason", [
    (at(9, 0, day=date(2029, 12, 31)), "too soon"),   # in the past
    (at(10, day=SATURDAY), "doesn't work on Saturdays"),
    (at(10, 15), "every 30 minutes"),
    (at(17, 0), "from 9:00 AM to 5:00 PM"),
    (at(8, 30), "from 9:00 AM to 5:00 PM"),
])
def test_bad_times_are_refused_with_a_reason(start, reason):
    with pytest.raises(SlotError, match=reason):
        check_slot(DOC, start, TZ, NOW)


def test_a_time_without_a_time_zone_means_clinic_time():
    assert check_slot(DOC, datetime(2030, 1, 7, 10, 0), TZ, NOW) == at(10)


def test_a_utc_time_is_converted_to_clinic_time():
    # 04:30 in UTC is 10:00 in India (UTC+5:30), which is a valid slot
    assert check_slot(DOC, datetime(2030, 1, 7, 4, 30, tzinfo=timezone.utc), TZ, NOW) == at(10)


def test_spoken_formats():
    assert clock(time(14, 30)) == "2:30 PM"
    assert spoken_when(at(10)) == "Monday, January 7th at 10:00 AM"
