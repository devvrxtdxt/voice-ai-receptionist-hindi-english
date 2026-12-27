r"""
The clinic's web API, built with FastAPI.

An API is a set of web addresses ("endpoints") that programs call to ask the
clinic system to do something. The voice bot is one of those programs.

Run it (from the My-Project folder, with the database running):
    .venv\Scripts\python -m uvicorn clinic.api:app --port 8000
Then open http://127.0.0.1:8000/docs in a browser to try every endpoint.

Two kinds of endpoints:
- Public: doctors, free times, the schedule board and the clinic's documents
  (/knowledge/search). No patient data, so no identity needed.
- Patient ("/me/..."): only for the patient THIS call has proved it is.
  1. POST /calls             -> get a call token
  2. POST /calls/verify      -> prove who you are (full name + date of birth)
     or POST /calls/register -> new patients: register (and that verifies the call)
  3. /me/appointments ...    -> your appointments only
  Every request sends the token in a header: X-Call-Token: <token>.
  Note there's no patient_id anywhere in these requests: the server knows
  who you are from the token, so nobody can just ask for someone else's number.
"""

import asyncio
import os
import threading
from contextlib import asynccontextmanager
from datetime import date, datetime

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, Field

from clinic import booking, identity
from clinic.db import clinic_timezone, database_url
from clinic.knowledge import KnowledgeBase, clinic_knowledge
from clinic.scheduling import clock, spoken_when

DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
POOL_SIZE = int(os.getenv("DB_POOL_SIZE", "10"))  # database connections this API keeps open
WAIT_FOR_DB = 10.0  # seconds a request may queue for a connection before we answer "busy" (503)


# ---- What goes in and out (FastAPI checks these shapes automatically) ---------

class DoctorOut(BaseModel):
    id: int
    name: str
    specialty: str
    working_days: list[str]
    hours: str


class SlotsOut(BaseModel):
    doctor_id: int
    day: date
    times: list[str]        # "10:00 AM", ... (easy to say out loud)
    starts: list[datetime]  # the same slots as full date-times (easy for programs)


class AppointmentOut(BaseModel):
    id: int
    doctor_id: int
    doctor_name: str
    start: datetime
    end: datetime
    when: str               # "Monday, December 28th at 10:00 AM"
    status: str
    reason: str | None


class BoardSlotOut(BaseModel):
    time: str    # "9:30 AM"
    start: datetime
    state: str   # "free", "booked" or "past"


class BoardDoctorOut(BaseModel):
    id: int
    name: str
    specialty: str
    days: list[list[BoardSlotOut]]  # one list per day in ScheduleOut.days ([] = not working)


class ScheduleOut(BaseModel):
    days: list[date]
    doctors: list[BoardDoctorOut]


class PassageOut(BaseModel):
    source: str        # "Fees and payment > Consultation fees"
    text: str
    similarity: float  # how close in meaning to the question (cosine, up to 1)


class KnowledgeOut(BaseModel):
    answerable: bool   # False: the documents don't cover it (the relevance gate)
    passages: list[PassageOut]
    best_similarity: float
    took_ms: float


class CallOut(BaseModel):
    call_token: str


class VerifyIn(BaseModel):
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    date_of_birth: date


class RegisterIn(BaseModel):
    first_name: str = Field(min_length=1, max_length=50)
    last_name: str = Field(min_length=1, max_length=50)
    date_of_birth: date
    phone: str = Field(min_length=7, max_length=25)


class RegisterOut(BaseModel):
    registered: bool
    first_name: str
    message: str


class VerifyOut(BaseModel):
    verified: bool
    first_name: str | None
    attempts_left: int
    message: str


class BookIn(BaseModel):
    doctor_id: int
    start: datetime = Field(description="e.g. 2026-12-28T10:00. Without a time zone, it means clinic time.")
    reason: str | None = Field(default=None, max_length=200)


class RescheduleIn(BaseModel):
    new_start: datetime


def appointment_out(a: booking.Appointment) -> AppointmentOut:
    return AppointmentOut(id=a.id, doctor_id=a.doctor_id, doctor_name=a.doctor_name, start=a.start, end=a.end,
                          when=spoken_when(a.start), status=a.status, reason=a.reason)


# ---- The app ------------------------------------------------------------------

def create_app(dbname: str | None = None, pool_size: int = POOL_SIZE,
               knowledge: KnowledgeBase | None = None) -> FastAPI:
    """
    Build the app. Tests pass a different database name, so real data is never touched,
    and can pass a small knowledge base instead of loading the clinic's.
    """

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # A "pool" keeps a few database connections open and lends one to each request.
        app.state.pool = ConnectionPool(database_url(dbname), kwargs={"autocommit": True},
                                        min_size=1, max_size=pool_size, open=True)
        # The doorman: only pool_size requests may use the database at once (see get_conn).
        app.state.db_slots = asyncio.Semaphore(pool_size)
        if knowledge is None and os.getenv("KNOWLEDGE_WARMUP", "1") == "1":
            # Load the knowledge base in the background now, so the first question doesn't wait for it.
            threading.Thread(target=clinic_knowledge, daemon=True).start()
        yield
        app.state.pool.close()

    app = FastAPI(title="Riverside Clinic API", lifespan=lifespan)

    async def get_conn(request: Request):
        """
        Lend this request a database connection, and take it back afterwards.

        Why the doorman (found by the Stage 9 load test): our endpoints are plain "def"
        functions, so FastAPI runs them on a pool of 40 worker threads. The old version
        waited for a database connection INSIDE one of those threads. With 50 requests at
        once (40 threads + 10 connections), all 40 threads could be stuck waiting for a
        connection, while the 10 requests holding connections waited for a free thread to
        finish on. Each side waited for the other: a deadlock, until a 30 s timeout.

        Now the waiting happens HERE, in the event loop, before any thread is taken. Only
        pool_size requests get past the door, so each one finds a free connection, and
        there are always threads to spare for them.
        """
        slots, pool = request.app.state.db_slots, request.app.state.pool
        try:
            await asyncio.wait_for(slots.acquire(), WAIT_FOR_DB)
        except TimeoutError:
            # Overloaded: say so quickly and honestly, instead of hanging.
            raise HTTPException(503, "The clinic system is busy. Please try again in a moment.",
                                headers={"Retry-After": "2"}) from None
        try:
            conn = await run_in_threadpool(pool.getconn)
            try:
                yield conn
            finally:
                await run_in_threadpool(pool.putconn, conn)
        finally:
            slots.release()

    def current_call(x_call_token: str | None = Header(default=None), conn=Depends(get_conn)) -> identity.Call:
        """Which call is this request part of? (From the X-Call-Token header.)"""
        if not x_call_token:
            raise identity.InvalidCall("Start a call first (POST /calls) and send its token in the X-Call-Token header.")
        return identity.get_call(conn, x_call_token)

    def verified_call(request: Request, call=Depends(current_call), conn=Depends(get_conn)) -> identity.Call:
        """THE GATE: only calls that have proved who they are get past this."""
        if call.patient_id is None:
            identity.audit(conn, call.id, None, request.url.path, False, result="not verified")
            raise identity.AccessDenied("Please verify your identity first, with your full name and date of birth.")
        return call

    def audited(conn, call: identity.Call, action: str, do, **details):
        """Run a patient action and record it in the audit log, whether it worked or not."""
        try:
            result = do()
        except booking.BookingError as error:
            identity.audit(conn, call.id, call.patient_id, action, False, result=str(error), **details)
            raise
        identity.audit(conn, call.id, call.patient_id, action, True, result="ok",
                       appointment_id=getattr(result, "id", None), **details)
        return result

    @app.exception_handler(booking.BookingError)
    def booking_error(_request: Request, error: booking.BookingError) -> JSONResponse:
        # Friendly errors become web responses with the right status code:
        # 401 unknown call, 403 not allowed, 404 not found, 409 slot taken, 422 breaks a rule.
        return JSONResponse(status_code=error.status, content={"detail": str(error)})

    # ---- Public: no patient data ----

    @app.get("/health")
    def health(conn=Depends(get_conn)) -> dict:
        conn.execute("SELECT 1")
        return {"status": "ok", "timezone": str(clinic_timezone(conn))}

    @app.get("/doctors")
    def doctors(conn=Depends(get_conn)) -> list[DoctorOut]:
        return [
            DoctorOut(id=d.id, name=d.name, specialty=d.specialty,
                      working_days=[DAY_NAMES[n - 1] for n in d.working_days],
                      hours=f"{clock(d.day_start)} to {clock(d.day_end)}")
            for d in booking.list_doctors(conn)
        ]

    @app.get("/doctors/{doctor_id}/availability")
    def availability(doctor_id: int, day: date, conn=Depends(get_conn)) -> SlotsOut:
        starts = booking.availability(conn, doctor_id, day)
        return SlotsOut(doctor_id=doctor_id, day=day, times=[clock(s) for s in starts], starts=starts)

    @app.get("/schedule")
    def schedule(days: int = Query(default=6, ge=1, le=14), conn=Depends(get_conn)) -> ScheduleOut:
        """Every slot for the next few working days: free, booked or past. Never says WHO booked."""
        board_days, board = booking.schedule_board(conn, days)
        return ScheduleOut(days=board_days, doctors=[
            BoardDoctorOut(id=d.id, name=d.name, specialty=d.specialty, days=[
                [BoardSlotOut(time=clock(start), start=start, state=state) for start, state in day.slots]
                for day in doctor_days
            ])
            for d, doctor_days in board.items()
        ])

    @app.get("/knowledge/search")
    def knowledge_search(q: str = Query(min_length=2, max_length=300),
                         top_k: int = Query(default=3, ge=1, le=5)) -> KnowledgeOut:
        """Search the clinic's documents (Stage 13, RAG). Public: they contain no patient data."""
        result = (knowledge or clinic_knowledge()).search(q, top_k)
        return KnowledgeOut(
            answerable=result.answerable, best_similarity=round(result.best_similarity, 3),
            took_ms=round(result.seconds * 1000, 1),
            passages=[PassageOut(source=p.chunk.source, text=p.chunk.text, similarity=round(p.similarity, 3))
                      for p in result.passages])

    # ---- Calls and identity ----

    @app.post("/calls", status_code=201)
    def start_call(conn=Depends(get_conn)) -> CallOut:
        return CallOut(call_token=str(identity.start_call(conn)))

    @app.post("/calls/verify")
    def verify(body: VerifyIn, call=Depends(current_call), conn=Depends(get_conn)) -> VerifyOut:
        result = identity.verify(conn, call, body.first_name, body.last_name, body.date_of_birth)
        message = (f"Thanks, {result.first_name}, you're verified." if result.verified
                   else "Those details don't match our records.")  # never say WHICH detail was wrong
        return VerifyOut(verified=result.verified, first_name=result.first_name,
                         attempts_left=result.attempts_left, message=message)

    @app.post("/calls/register", status_code=201)
    def register(body: RegisterIn, call=Depends(current_call), conn=Depends(get_conn)) -> RegisterOut:
        """A new patient registers. The call is then verified as them, so they can book."""
        today = datetime.now(clinic_timezone(conn)).date()
        result = identity.register(conn, call, body.first_name, body.last_name, body.date_of_birth, body.phone, today)
        return RegisterOut(registered=True, first_name=result.first_name,
                           message=f"Welcome, {result.first_name}. You're registered, and verified on this call.")

    @app.post("/calls/end")
    def end_call(call=Depends(current_call), conn=Depends(get_conn)) -> dict:
        identity.end_call(conn, call)
        return {"ended": True}

    # ---- Patient data: only for the verified caller ----

    @app.get("/me/appointments")
    def my_appointments(call=Depends(verified_call), conn=Depends(get_conn)) -> list[AppointmentOut]:
        found = audited(conn, call, "list_appointments", lambda: booking.patient_appointments(conn, call.patient_id))
        return [appointment_out(a) for a in found]

    @app.post("/me/appointments", status_code=201)
    def book(body: BookIn, call=Depends(verified_call), conn=Depends(get_conn)) -> AppointmentOut:
        appt = audited(conn, call, "book_appointment",
                       lambda: booking.book(conn, body.doctor_id, call.patient_id, body.start, body.reason),
                       doctor_id=body.doctor_id, start=body.start.isoformat())
        return appointment_out(appt)

    @app.post("/me/appointments/{appointment_id}/cancel")
    def cancel(appointment_id: int, call=Depends(verified_call), conn=Depends(get_conn)) -> AppointmentOut:
        appt = audited(conn, call, "cancel_appointment",
                       lambda: booking.cancel(conn, appointment_id, call.patient_id),
                       requested_id=appointment_id)
        return appointment_out(appt)

    @app.post("/me/appointments/{appointment_id}/reschedule")
    def reschedule(appointment_id: int, body: RescheduleIn, call=Depends(verified_call),
                   conn=Depends(get_conn)) -> AppointmentOut:
        appt = audited(conn, call, "reschedule_appointment",
                       lambda: booking.reschedule(conn, appointment_id, call.patient_id, body.new_start),
                       requested_id=appointment_id, new_start=body.new_start.isoformat())
        return appointment_out(appt)

    return app


app = create_app()  # what "uvicorn clinic.api:app" runs
