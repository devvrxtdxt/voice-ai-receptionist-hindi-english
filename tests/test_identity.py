"""
Identity and privacy rules (clinic/identity.py and the /me endpoints).

Each test is one way someone might try to reach a patient's data without
proving who they are. All of them must fail, and all must be audited.
"""

import pytest
from fastapi.testclient import TestClient
from psycopg import errors

from clinic import booking
from clinic.api import create_app

ONE = {"first_name": "Test", "last_name": "One", "date_of_birth": "1980-01-01"}  # patient 1
TWO = {"first_name": "Test", "last_name": "Two", "date_of_birth": "1990-02-02"}  # patient 2


@pytest.fixture
def client(db, test_db):
    with TestClient(create_app(test_db)) as client:
        yield client


def new_call(client) -> dict:
    return {"X-Call-Token": client.post("/calls").json()["call_token"]}


def verify(client, headers, details):
    return client.post("/calls/verify", headers=headers, json=details)


# ---- No access without a verified call ----

def test_no_token_means_401(client):
    assert client.get("/me/appointments").status_code == 401


def test_made_up_token_means_401(client):
    for token in ("not-a-token", "00000000-0000-0000-0000-000000000000"):
        assert client.get("/me/appointments", headers={"X-Call-Token": token}).status_code == 401


def test_unverified_call_means_403(client):
    response = client.get("/me/appointments", headers=new_call(client))
    assert response.status_code == 403
    assert "verify your identity" in response.json()["detail"]


# ---- Verifying ----

def test_correct_details_verify_ignoring_case_and_spaces(client):
    response = verify(client, new_call(client), {**ONE, "first_name": "  test ", "last_name": "ONE"})
    assert response.json() == {"verified": True, "first_name": "Test", "attempts_left": 3,
                               "message": "Thanks, Test, you're verified."}


def test_wrong_details_say_nothing_about_what_was_wrong(client):
    response = verify(client, new_call(client), {**ONE, "date_of_birth": "1980-01-02"}).json()
    assert response == {"verified": False, "first_name": None, "attempts_left": 2,
                        "message": "Those details don't match our records."}


def test_three_wrong_guesses_lock_the_call(client):
    headers = new_call(client)
    for day in ("02", "03", "04"):
        assert not verify(client, headers, {**ONE, "date_of_birth": f"1980-01-{day}"}).json()["verified"]
    # Even the RIGHT details are refused now: no more guessing on this call.
    locked = verify(client, headers, ONE)
    assert locked.status_code == 403
    assert "too many attempts" in locked.json()["detail"]


def test_verification_belongs_to_one_call_only(client):
    verify(client, new_call(client), ONE)
    # A brand-new call starts unverified, even moments later.
    assert client.get("/me/appointments", headers=new_call(client)).status_code == 403


def test_ended_call_token_stops_working(client):
    headers = new_call(client)
    verify(client, headers, ONE)
    client.post("/calls/end", headers=headers)
    assert client.get("/me/appointments", headers=headers).status_code == 401


def test_call_expires_after_an_hour(client, db):
    headers = new_call(client)
    verify(client, headers, ONE)
    db.execute("UPDATE calls SET started_at = now() - interval '2 hours'")
    assert client.get("/me/appointments", headers=headers).status_code == 401


# ---- Other patients' data ----

def test_you_only_ever_see_your_own_appointments(client, db, at):
    booking.book(db, 1, 2, at(10))  # patient 2's appointment
    me = new_call(client)
    verify(client, me, ONE)
    assert client.get("/me/appointments", headers=me).json() == []


def test_you_cannot_cancel_someone_elses_appointment(client, db, at):
    theirs = booking.book(db, 1, 2, at(10))  # patient 2's appointment
    me = new_call(client)
    verify(client, me, ONE)
    response = client.post(f"/me/appointments/{theirs.id}/cancel", headers=me)
    assert response.status_code == 404  # it doesn't even admit the appointment exists
    assert booking.get_appointment(db, theirs.id).status == "booked"


# ---- The audit log ----

def test_everything_is_audited_without_birth_dates(client, db, monday):
    me = new_call(client)
    client.get("/me/appointments", headers=me)                                      # refused: not verified
    verify(client, me, {**ONE, "date_of_birth": "1999-09-09"})                      # wrong
    verify(client, me, ONE)                                                         # right
    client.post("/me/appointments", headers=me, json={"doctor_id": 1, "start": f"{monday}T10:00"})  # booked

    rows = db.execute("SELECT action, allowed, details FROM audit_log ORDER BY id").fetchall()
    assert [(action, allowed) for action, allowed, _ in rows] == [
        ("/me/appointments", False),
        ("verify_identity", False),
        ("verify_identity", True),
        ("book_appointment", True),
    ]
    everything_logged = str(rows)
    assert "1980-01-01" not in everything_logged and "1999-09-09" not in everything_logged


def test_the_audit_log_cannot_be_changed_or_deleted(client, db):
    verify(client, new_call(client), ONE)
    with pytest.raises(errors.RaiseException, match="never changed"):
        db.execute("UPDATE audit_log SET allowed = false")
    with pytest.raises(errors.RaiseException, match="never changed"):
        db.execute("DELETE FROM audit_log")


# ---- New patients (Stage 11) ----

NEW = {"first_name": "Priya", "last_name": "Sharma", "date_of_birth": "1995-03-14", "phone": "98765 43210"}


def register(client, headers, details):
    return client.post("/calls/register", headers=headers, json=details)


def test_a_new_patient_registers_and_can_book_straight_away(client, db, monday):
    me = new_call(client)
    response = register(client, me, NEW)
    assert response.status_code == 201 and response.json()["first_name"] == "Priya"
    booked = client.post("/me/appointments", headers=me, json={"doctor_id": 1, "start": f"{monday}T10:00"})
    assert booked.status_code == 201

    # On a later call, the new patient verifies like anyone else.
    later = new_call(client)
    assert verify(client, later, {k: NEW[k] for k in ("first_name", "last_name", "date_of_birth")}).json()["verified"]

    # The audit log has the registration, without the birth date or phone number.
    details = db.execute("SELECT details::text FROM audit_log WHERE action = 'register_patient'").fetchone()[0]
    assert "registered" in details and "1995" not in details and "98765" not in details


def test_registering_someone_who_is_already_a_patient_is_refused(client, db):
    me = new_call(client)
    response = register(client, me, {**ONE, "first_name": "  TEST ", "phone": "555 0001"})
    assert response.status_code == 409
    assert db.execute("SELECT count(*) FROM patients").fetchone()[0] == 2  # no duplicate created
    assert client.get("/me/appointments", headers=me).status_code == 403  # and NOT verified by it
    # It counts as a failed attempt, so "register" can't be used to test who's a patient.
    attempts = db.execute("SELECT failed_attempts FROM calls WHERE id = %s", (me["X-Call-Token"],)).fetchone()[0]
    assert attempts == 1


def test_the_database_itself_refuses_duplicate_patients(db):
    with pytest.raises(errors.UniqueViolation):
        db.execute("INSERT INTO patients (first_name, last_name, date_of_birth, phone) "
                   "VALUES ('TEST', ' one ', '1980-01-01', '5550009')")


def test_no_registering_on_a_call_that_is_already_verified(client):
    me = new_call(client)
    verify(client, me, ONE)
    assert register(client, me, NEW).status_code == 403


def test_no_registering_after_too_many_attempts(client):
    me = new_call(client)
    for _ in range(3):
        verify(client, me, {**ONE, "date_of_birth": "1981-01-01"})
    assert register(client, me, NEW).status_code == 403


@pytest.mark.parametrize("change, reason", [
    ({"date_of_birth": "2999-01-01"}, "in the future"),
    ({"date_of_birth": "1850-01-01"}, "too long ago"),
    ({"phone": "12-34-5"}, "digits"),
    ({"last_name": "R2D2"}, "spell"),
])
def test_impossible_details_are_refused_with_a_reason(client, change, reason):
    response = register(client, new_call(client), {**NEW, **change})
    assert response.status_code == 422 and reason in response.json()["detail"]
