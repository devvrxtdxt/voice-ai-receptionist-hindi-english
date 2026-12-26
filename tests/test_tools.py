"""
The bot's tools (voicebot/tools.py), run against the real API code and the
clinic_test database, with no server and no LLM. FastAPI's TestClient stands in
for the network.
"""

import pytest
from fastapi.testclient import TestClient

from clinic.api import create_app
from voicebot.tools import TOOL_SCHEMAS, ClinicTools, tool_event


@pytest.fixture
def tools(db, test_db):
    with TestClient(create_app(test_db)) as http:
        tools = ClinicTools(http=http)
        tools.start_call()
        yield tools


def test_every_tool_schema_has_a_matching_handler():
    for schema in TOOL_SCHEMAS:
        assert hasattr(ClinicTools, f"_tool_{schema['function']['name']}")


def test_patient_ids_are_never_tool_parameters():
    for schema in TOOL_SCHEMAS:
        assert "patient_id" not in schema["function"]["parameters"]["properties"]


def test_check_availability_is_short_and_speakable(tools, monday):
    result = tools.run("check_availability", {"doctor_id": 2, "date": monday.isoformat()})
    assert result == {"date": f"Monday, {monday:%B} {monday.day}",
                      "free_times": ["10:00 AM", "10:30 AM", "11:00 AM", "11:30 AM"]}


def test_patient_tools_refuse_before_verification(tools, monday):
    tools.caller_spoke()
    result = tools.run("book_appointment", {"doctor_id": 1, "start": f"{monday}T10:00"})
    assert "verify your identity" in result["error"]  # refused straight away, not "please confirm"


def verify_as_test_one(tools):
    assert tools.run("verify_identity", '{"first_name": "Test", "last_name": "One", "date_of_birth": "1980-01-01"}')["verified"]


def test_booking_needs_the_callers_yes_in_a_later_turn(tools, monday):
    verify_as_test_one(tools)
    request = {"doctor_id": 1, "start": f"{monday}T10:00", "reason": "Check-up"}

    tools.caller_spoke()                                   # caller: "10 AM please"
    first = tools.run("book_appointment", request)
    assert "needs_confirmation" in first and "Dr. Test Weekday" in first["needs_confirmation"]
    assert "needs_confirmation" in tools.run("book_appointment", request)  # asking again in the SAME turn: still no
    assert tools.run("list_my_appointments", {})["appointments"] == "none"  # nothing booked yet

    tools.caller_spoke()                                   # caller: "yes"
    booked = tools.run("book_appointment", {**request, "start": f"{monday}T10:00:00"})  # same time, written differently
    assert booked["booked"] is True and booked["when"].endswith("at 10:00 AM")
    assert tools.run("list_my_appointments", {})["appointments"][0]["appointment_id"] == booked["appointment_id"]


def test_changing_the_details_needs_a_new_confirmation(tools, monday):
    verify_as_test_one(tools)
    tools.caller_spoke()
    tools.run("book_appointment", {"doctor_id": 1, "start": f"{monday}T10:00"})
    tools.caller_spoke()  # caller: "actually, make it 11"
    assert "needs_confirmation" in tools.run("book_appointment", {"doctor_id": 1, "start": f"{monday}T11:00"})


def test_cancel_also_needs_confirmation_and_only_sees_your_own(tools, monday):
    verify_as_test_one(tools)
    tools.caller_spoke()
    tools.run("book_appointment", {"doctor_id": 1, "start": f"{monday}T10:00"})
    tools.caller_spoke()
    appt_id = tools.run("book_appointment", {"doctor_id": 1, "start": f"{monday}T10:00"})["appointment_id"]

    assert "couldn't find" in tools.run("cancel_appointment", {"appointment_id": 999})["error"]
    tools.caller_spoke()
    assert "needs_confirmation" in tools.run("cancel_appointment", {"appointment_id": appt_id})
    tools.caller_spoke()
    assert tools.run("cancel_appointment", {"appointment_id": appt_id})["cancelled"] is True


def test_a_past_date_gets_a_clear_error_not_no_times(tools):
    assert "already passed" in tools.run("check_availability", {"doctor_id": 1, "date": "2020-01-06"})["error"]


def test_errors_come_back_as_sentences_not_crashes(tools):
    assert tools.run("no_such_tool", {}) == {"error": "There's no tool called no_such_tool."}
    assert "valid JSON" in tools.run("check_availability", "{not json")["error"]
    assert "Wrong details" in tools.run("check_availability", {"doctor_id": 1})["error"]  # missing date
    bad_date = tools.run("verify_identity", {"first_name": "A", "last_name": "B", "date_of_birth": "May 5th"})
    assert bad_date == {"error": "These details were missing or in the wrong format: date_of_birth."}


def test_tool_events_for_the_call_page_hide_the_birth_date():
    event = tool_event("verify_identity", '{"first_name": "Test", "last_name": "One", "date_of_birth": "1980-01-01"}',
                       {"verified": True, "message": "Thanks, Test, you're verified.", "attempts_left": 3})
    assert event["args"] == {"first_name": "Test", "last_name": "One", "date_of_birth": "(hidden)"}
    assert "1980" not in str(event)


def test_registering_needs_the_callers_yes_and_keeps_details_out_of_logs(tools):
    details = {"first_name": "Priya", "last_name": "Sharma", "date_of_birth": "1995-03-14", "phone": "9876543210"}

    tools.caller_spoke()                                   # caller gives their details
    first = tools.run("register_new_patient", details)
    assert "needs_confirmation" in first
    assert "1995" not in str(first) and "9876" not in str(first)  # this text reaches logs and the screen
    assert "needs_confirmation" in tools.run("register_new_patient", details)  # same turn: still no
    assert "error" in tools.run("list_my_appointments", {})  # not registered, so not verified

    tools.caller_spoke()                                   # caller: "yes, that's right"
    done = tools.run("register_new_patient", details)
    assert done["registered"] is True and done["first_name"] == "Priya"
    assert tools.run("list_my_appointments", {})["appointments"] == "none"  # verified now

    shown = str(tool_event("register_new_patient", details, done))
    assert "1995" not in shown and "98765" not in shown and "(ends in 3210)" in shown


def test_registering_a_bad_birth_date_format_is_caught_before_asking(tools):
    result = tools.run("register_new_patient", {"first_name": "A", "last_name": "B",
                                                "date_of_birth": "14/03/1995", "phone": "9876543210"})
    assert "YYYY-MM-DD" in result["error"]
