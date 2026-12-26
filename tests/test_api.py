"""
The web API (clinic/api.py), called the way the voice bot calls it, against the
clinic_test database. Identity and privacy rules are in test_identity.py.
"""

import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from clinic.api import create_app


@pytest.fixture
def client(db, test_db):
    # "with" runs the app's startup and shutdown (opening and closing the connection pool).
    with TestClient(create_app(test_db)) as client:
        yield client


def verified_headers(client, first="Test", last="One", dob="1980-01-01") -> dict:
    """Start a call and verify it as a patient. Returns the headers to send."""
    headers = {"X-Call-Token": client.post("/calls").json()["call_token"]}
    assert client.post("/calls/verify", headers=headers,
                       json={"first_name": first, "last_name": last, "date_of_birth": dob}).json()["verified"]
    return headers


def test_health(client):
    assert client.get("/health").json() == {"status": "ok", "timezone": "Asia/Kolkata"}


def test_doctors_are_public(client):
    first = client.get("/doctors").json()[0]
    assert first["name"] == "Dr. Test Weekday"
    assert first["working_days"][0] == "Monday" and first["hours"] == "9:00 AM to 5:00 PM"


def test_availability_is_public(client, monday):
    body = client.get("/doctors/2/availability", params={"day": monday.isoformat()}).json()
    assert body["times"] == ["10:00 AM", "10:30 AM", "11:00 AM", "11:30 AM"]


def test_book_then_someone_else_tries_the_same_slot(client, monday):
    one, two = verified_headers(client), verified_headers(client, "Test", "Two", "1990-02-02")
    request = {"doctor_id": 1, "start": f"{monday}T10:00", "reason": "Check-up"}

    first = client.post("/me/appointments", headers=one, json=request)
    assert first.status_code == 201
    assert first.json()["when"].endswith("at 10:00 AM")

    second = client.post("/me/appointments", headers=two, json=request)
    assert second.status_code == 409
    assert second.json()["detail"] == "Sorry, that time has just been booked by someone else."


def test_rule_breaking_times_get_422_with_a_reason(client, monday):
    response = client.post("/me/appointments", headers=verified_headers(client),
                           json={"doctor_id": 1, "start": f"{monday}T08:00"})
    assert response.status_code == 422
    assert "9:00 AM to 5:00 PM" in response.json()["detail"]


def test_missing_fields_are_refused_by_fastapi(client):
    assert client.post("/me/appointments", headers=verified_headers(client), json={"doctor_id": 1}).status_code == 422


def test_list_reschedule_cancel(client, monday):
    me = verified_headers(client)
    booked = client.post("/me/appointments", headers=me, json={"doctor_id": 1, "start": f"{monday}T10:00"}).json()

    moved = client.post(f"/me/appointments/{booked['id']}/reschedule", headers=me,
                        json={"new_start": f"{monday}T11:00"}).json()
    assert moved["when"].endswith("at 11:00 AM")
    assert [a["id"] for a in client.get("/me/appointments", headers=me).json()] == [moved["id"]]

    cancelled = client.post(f"/me/appointments/{moved['id']}/cancel", headers=me).json()
    assert cancelled["status"] == "cancelled"
    assert client.get("/me/appointments", headers=me).json() == []


def test_many_requests_at_once_do_not_deadlock(db, test_db):
    """
    The Stage 9 load test found a deadlock: once (40 worker threads + pool size) requests
    arrived together, every thread could be stuck waiting for a database connection while
    the requests holding connections waited for a thread. With a pool of 2, 60 requests
    at once used to hang until a 30 s timeout. The doorman in get_conn prevents it.
    """
    with TestClient(create_app(test_db, pool_size=2)) as client, ThreadPoolExecutor(60) as callers:
        start = time.perf_counter()
        codes = list(callers.map(lambda _: client.get("/doctors").status_code, range(60)))
        took = time.perf_counter() - start
    assert codes == [200] * 60
    assert took < 10, f"60 requests took {took:.1f} s: something is waiting that shouldn't be"


def test_schedule_is_public_and_never_says_who(client, monday):
    me = verified_headers(client)
    client.post("/me/appointments", headers=me, json={"doctor_id": 1, "start": f"{monday}T10:00"})
    response = client.get("/schedule", params={"days": 14})
    body = response.json()
    weekday_doctor = body["doctors"][0]
    monday_slots = weekday_doctor["days"][body["days"].index(monday.isoformat())]
    assert {"time": "10:00 AM", "state": "booked"}.items() <= monday_slots[2].items()
    assert "Test" not in response.text.replace("Dr. Test", "")  # no patient names anywhere
