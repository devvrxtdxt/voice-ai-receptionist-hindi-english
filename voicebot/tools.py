"""
The brain's tools: how it checks availability and books for real.

An LLM can only write text. "Tool calling" lets it write a structured REQUEST
instead, like: please run check_availability with doctor_id=2, date=2026-12-28.
OUR code decides whether and how to carry it out, then hands the result back
for the brain to put into words.

Two parts:
- TOOL_SCHEMAS: descriptions of each tool, in the JSON format the model reads.
  The model chooses tools from these descriptions, so they're written carefully.
- ClinicTools: carries out the requests by calling the clinic API (Stage 6).

Security by design: no tool takes a patient_id. The brain never handles patient
numbers it could be tricked into changing. The clinic API knows who the caller
is from this call's token, and refuses patient data until they've verified.
"""

import json
from datetime import date, datetime

import httpx

DEFAULT_API = "http://127.0.0.1:8000"


def _tool(name: str, description: str, **params: dict) -> dict:
    """Build one tool description in the OpenAI format. Every listed parameter is required
    unless its description starts with "Optional"."""
    required = [p for p, spec in params.items() if not spec.get("description", "").startswith("Optional")]
    return {"type": "function", "function": {
        "name": name,
        "description": description,
        "parameters": {"type": "object", "properties": params, "required": required},
    }}


# The confirmation rule lives in the code (_confirm_first). The descriptions must match it:
# they used to say "only after they have said yes", so models asked "shall I book it?"
# themselves, and then the tool asked again: callers had to say yes twice.
CONFIRM = ("Call it as soon as the caller has said what they want: the first call only returns the details to read back, and nothing happens until you call it again with the same details after they say yes.")

TOOL_SCHEMAS = [
    _tool("check_availability",
          "Find free 30-minute appointment times for one doctor on one date. Anyone may use this.",
          doctor_id={"type": "integer", "description": "The doctor's id from the doctor list."},
          date={"type": "string", "description": "The date, as YYYY-MM-DD."}),
    _tool("search_clinic_info",
          "Search the clinic's own documents: fees and payment, insurance, appointment and cancellation rules, "
          "preparing for tests and getting results, vaccinations, what to bring, the doctors' backgrounds and "
          "languages, the address, getting here and parking, emergencies, privacy and medical records. Use it "
          "for any question about the clinic that the doctor list and the appointment tools don't answer. "
          "Anyone may use it.",
          question={"type": "string",
                    "description": "The caller's question, in English (translate it if they spoke Hindi)."}),
    _tool("verify_identity",
          "Check the caller's identity. Required before any of their appointments can be seen or changed. "
          "Only use it once the caller has told you their full name and date of birth.",
          first_name={"type": "string"},
          last_name={"type": "string"},
          date_of_birth={"type": "string", "description": "The caller's date of birth, as YYYY-MM-DD."}),
    _tool("register_new_patient",
          "Register a caller who has never been a patient here, so they can book. Only use it when the caller "
          "says they are new, or verify_identity found no match and they confirm they've never visited. "
          "Collect their first name, last name, date of birth and phone number first. Registering also "
          "verifies them on this call. " + CONFIRM,
          first_name={"type": "string"},
          last_name={"type": "string"},
          date_of_birth={"type": "string", "description": "The caller's date of birth, as YYYY-MM-DD."},
          phone={"type": "string", "description": "The caller's phone number, digits only."}),
    _tool("list_my_appointments",
          "List the verified caller's upcoming appointments, with their appointment ids."),
    _tool("book_appointment",
          "Book a 30-minute appointment for the verified caller. " + CONFIRM,
          doctor_id={"type": "integer"},
          start={"type": "string", "description": "Start time in clinic time, as YYYY-MM-DDTHH:MM."},
          reason={"type": "string", "description": "Optional. A few words on why they're coming in."}),
    _tool("cancel_appointment",
          "Cancel one of the verified caller's appointments. " + CONFIRM,
          appointment_id={"type": "integer", "description": "From list_my_appointments."}),
    _tool("reschedule_appointment",
          "Move one of the verified caller's appointments to a new time with the same doctor. " + CONFIRM,
          appointment_id={"type": "integer", "description": "From list_my_appointments."},
          new_start={"type": "string", "description": "New start time in clinic time, as YYYY-MM-DDTHH:MM."}),
]


class ClinicTools:
    """Carries out the brain's tool requests by calling the clinic API."""

    schemas = TOOL_SCHEMAS

    def __init__(self, base_url: str = DEFAULT_API, http: httpx.Client | None = None):
        # `http` lets tests pass in FastAPI's TestClient, which works like httpx.Client
        # but talks to the app directly, with no server running.
        self.http = http or httpx.Client(base_url=base_url, timeout=10)
        self.call_token: str | None = None
        self.caller_turn = 0            # how many times the caller has spoken on this call
        self.pending: dict | None = None  # the change waiting for the caller's yes
        self._doctors: list[dict] | None = None

    @classmethod
    def connect(cls, base_url: str = DEFAULT_API) -> "ClinicTools":
        """Make sure the clinic API is running, with a helpful message if it isn't."""
        tools = cls(base_url)
        try:
            tools.http.get("/health").raise_for_status()
        except httpx.HTTPError:
            raise SystemExit(
                f"Can't reach the clinic API at {base_url}. Start Docker Desktop, then run:\n"
                "  docker compose up -d\n"
                "  .venv\\Scripts\\python -m uvicorn clinic.api:app --port 8000"
            ) from None
        return tools

    # ---- The call itself (run by our code, not by the brain) ----

    def start_call(self) -> None:
        self.call_token = self.http.post("/calls").raise_for_status().json()["call_token"]
        self.caller_turn, self.pending, self._doctors = 0, None, None

    def end_call(self) -> None:
        if self.call_token:
            self.http.post("/calls/end", headers=self._headers())
            self.call_token = None

    def doctors(self) -> list[dict]:
        return self.http.get("/doctors").raise_for_status().json()

    # ---- What the brain can ask for ----

    def run(self, name: str, arguments: str | dict) -> dict:
        """
        Carry out one tool request. Always returns a result for the brain, never
        crashes: bad requests come back as {"error": "..."} so the brain can explain
        or try again.
        """
        try:
            args = json.loads(arguments or "{}") if isinstance(arguments, str) else arguments
        except json.JSONDecodeError:
            return {"error": "The tool arguments weren't valid JSON."}
        handler = getattr(self, f"_tool_{name}", None)
        if handler is None:
            return {"error": f"There's no tool called {name}."}
        try:
            return handler(**args)
        except TypeError as error:  # missing or unexpected arguments
            return {"error": f"Wrong details for {name}: {error}"}
        except httpx.HTTPError:
            return {"error": "The clinic system isn't reachable right now."}

    def _tool_check_availability(self, doctor_id: int, date: str) -> dict:
        body = self._request("GET", f"/doctors/{doctor_id}/availability", params={"day": date})
        if "error" in body:
            return body
        return {"date": _spoken_date(body["day"]), "free_times": body["times"] or "none"}

    def _tool_search_clinic_info(self, question: str) -> dict:
        """RAG (Stage 13): the passages of the clinic's documents that answer the question, or "not found"."""
        body = self._request("GET", "/knowledge/search", params={"q": question})
        if "error" in body:
            return body
        if not body["answerable"]:
            return {"found": False,
                    "note": "The clinic's documents don't cover this. Say you don't have that information and "
                            "suggest asking the front desk. Don't answer from general knowledge."}
        return {"found": True,
                "passages": [{"source": p["source"], "text": p["text"]} for p in body["passages"]],
                "note": "Answer ONLY from these passages, in a sentence or two, and say briefly where it's from "
                        "(for example \"our fees page says...\"). If they don't answer the exact question, say so."}

    def _tool_verify_identity(self, first_name: str, last_name: str, date_of_birth: str) -> dict:
        body = self._request("POST", "/calls/verify",
                             json={"first_name": first_name, "last_name": last_name, "date_of_birth": date_of_birth})
        if "error" in body:
            return body
        return {"verified": body["verified"], "message": body["message"], "attempts_left": body["attempts_left"]}

    def _tool_register_new_patient(self, first_name: str, last_name: str, date_of_birth: str, phone: str) -> dict:
        if not all(str(value).strip() for value in (first_name, last_name, date_of_birth, phone)):
            return {"error": "Ask the caller for their first name, last name, date of birth and phone number "
                             "first, then use this tool."}
        try:
            date.fromisoformat(date_of_birth)
        except ValueError:
            return {"error": "The date of birth must be written as YYYY-MM-DD."}
        details = {"first_name": first_name, "last_name": last_name, "date_of_birth": date_of_birth, "phone": phone}
        return self._confirm_first(
            ("register", first_name.strip().casefold(), last_name.strip().casefold(), date_of_birth,
             "".join(ch for ch in phone if ch.isdigit())),
            # The birth date and phone number are NOT written here: this text ends up in logs and
            # on the call page. The brain already knows them from the caller.
            f"registering {first_name} {last_name} as a new patient, with the date of birth and phone number "
            f"they gave you (say all of them back). They aren't registered or verified yet, so don't book anything "
            f"until they've said yes and this tool has said registered",
            lambda: self._registered(self._request("POST", "/calls/register", json=details)),
        )

    @staticmethod
    def _registered(body: dict) -> dict:
        if "error" in body:
            return body
        return {"registered": True, "first_name": body["first_name"], "message": body["message"],
                "note": "They are verified on this call now: don't use verify_identity, go straight on."}

    def _tool_list_my_appointments(self) -> dict:
        body = self._request("GET", "/me/appointments")
        if isinstance(body, dict):  # an error
            return body
        return {"appointments": [_short(a) for a in body] or "none"}

    def _tool_book_appointment(self, doctor_id: int, start: str, reason: str | None = None) -> dict:
        when = _spoken_time(start)
        if when is None:
            return {"error": "The start time must be written as YYYY-MM-DDTHH:MM."}
        doctor = next((d["name"] for d in self._doctor_list() if d["id"] == doctor_id), None)
        if doctor is None:
            return {"error": f"There's no doctor with id {doctor_id}."}
        if "error" in (mine := self._my_appointments()):  # not verified yet: say so before anything else
            return mine
        return self._confirm_first(
            ("book", doctor_id, when), f"an appointment with {doctor} on {when}",
            lambda: self._done("booked", self._request(
                "POST", "/me/appointments", json={"doctor_id": doctor_id, "start": start,
                                                  "reason": reason or None})),  # "" means no reason
        )

    def _tool_cancel_appointment(self, appointment_id: int) -> dict:
        appt = self._find_mine(appointment_id)
        if "error" in appt:
            return appt
        return self._confirm_first(
            ("cancel", appointment_id), f"cancel the appointment with {appt['doctor_name']} on {appt['when']}",
            lambda: self._done("cancelled", self._request("POST", f"/me/appointments/{appointment_id}/cancel")),
        )

    def _tool_reschedule_appointment(self, appointment_id: int, new_start: str) -> dict:
        new_when = _spoken_time(new_start)
        if new_when is None:
            return {"error": "The new start time must be written as YYYY-MM-DDTHH:MM."}
        appt = self._find_mine(appointment_id)
        if "error" in appt:
            return appt
        return self._confirm_first(
            ("move", appointment_id, new_when),
            f"move the appointment with {appt['doctor_name']} on {appt['when']} to {new_when}",
            lambda: self._done("rescheduled", self._request(
                "POST", f"/me/appointments/{appointment_id}/reschedule", json={"new_start": new_start})),
        )

    # ---- The confirmation rule ----

    def caller_spoke(self) -> None:
        """The brain calls this each time the caller says something (see _confirm_first)."""
        self.caller_turn += 1

    def _confirm_first(self, request: tuple, summary: str, do) -> dict:
        """
        THE CONFIRMATION RULE, enforced in code: a booking, cancellation or move only
        happens if the SAME request was already read back to the caller in an EARLIER
        turn, so they've heard the details and had a chance to answer.

        The prompt asks for this too, but in a scripted call a model booked the moment
        the caller said "Eleven AM", without reading anything back. So the first time
        it asks, the tool just says "read this back"; only a repeat of the same request
        after the caller has spoken again actually goes through.
        """
        if self.pending and self.pending["request"] == request and self.pending["turn"] < self.caller_turn:
            self.pending = None
            return do()
        self.pending = {"request": request, "turn": self.caller_turn}
        return {"needs_confirmation": f"Nothing has been done yet. Read this back to the caller and ask if it's "
                                      f"right: {summary}. Don't call this tool again until they answer. If they "
                                      f"say yes, call it again with exactly the same details."}

    # ---- Helpers ----

    def _doctor_list(self) -> list[dict]:
        if self._doctors is None:
            self._doctors = self.doctors()
        return self._doctors

    def _my_appointments(self) -> dict:
        body = self._request("GET", "/me/appointments")
        return body if isinstance(body, dict) else {"appointments": body}

    def _find_mine(self, appointment_id: int) -> dict:
        """One of the caller's own upcoming appointments, or an error."""
        mine = self._my_appointments()
        if "error" in mine:
            return mine
        found = next((a for a in mine["appointments"] if a["id"] == appointment_id), None)
        return found or {"error": "I couldn't find a booked appointment with that number for this caller."}

    @staticmethod
    def _done(what: str, body: dict) -> dict:
        return body if "error" in body else {what: True, **_short(body)}

    def _headers(self) -> dict:
        return {"X-Call-Token": self.call_token} if self.call_token else {}

    def _request(self, method: str, path: str, **kwargs) -> dict | list:
        """Call the API. Errors become {"error": "<a sentence the brain can pass on>"}."""
        response = self.http.request(method, path, headers=self._headers(), **kwargs)
        if response.is_success:
            return response.json()
        detail = response.json().get("detail", "Something went wrong.")
        if isinstance(detail, list):  # FastAPI's format check failed (e.g. a badly written date)
            fields = ", ".join(str(problem["loc"][-1]) for problem in detail)
            detail = f"These details were missing or in the wrong format: {fields}."
        return {"error": detail}


def safe_arguments(arguments: str | dict) -> dict:
    """
    A tool request's details, safe to show or log. Birth dates are hidden and phone numbers
    cut to their last 4 digits: logs and screens often end up where they shouldn't, so they
    shouldn't contain secrets or more personal details than needed.
    """
    try:
        args = json.loads(arguments or "{}") if isinstance(arguments, str) else dict(arguments)
    except json.JSONDecodeError:
        args = {"raw": arguments}
    if "date_of_birth" in args:
        args["date_of_birth"] = "(hidden)"
    if "phone" in args:  # a phone number is personal too: keep only the last 4 digits
        digits = "".join(ch for ch in str(args["phone"]) if ch.isdigit())
        args["phone"] = f"(ends in {digits[-4:]})"
    return args


def describe_tool_call(name: str, arguments: str | dict, result: dict) -> str:
    """One line for the terminal: what the brain asked for and what came back."""
    shown_args = ", ".join(f"{key}={value!r}" for key, value in safe_arguments(arguments).items())
    return f"[tool] {name}({shown_args}) -> {json.dumps(result)[:160]}"


def tool_event(name: str, arguments: str | dict, result: dict) -> dict:
    """The same thing for the call page, as structured data it can draw a card from."""
    return {"type": "tool", "name": name, "args": safe_arguments(arguments), "result": result,
            "text": describe_tool_call(name, arguments, result)}


def _short(appointment: dict) -> dict:
    """Only what the brain needs: fewer words sent means fewer tokens and less to get confused by."""
    return {"appointment_id": appointment["id"], "doctor": appointment["doctor_name"],
            "when": appointment["when"], "reason": appointment["reason"]}


def _spoken_date(iso_day: str) -> str:
    """ "2026-12-28" -> "Monday, December 28" """
    day = date.fromisoformat(iso_day)
    return f"{day:%A, %B} {day.day}"


def _spoken_time(iso_start: str) -> str | None:
    """ "2027-01-01T11:00" -> "Friday, January 1st at 11:00 AM" (None if it isn't a valid time)."""
    try:
        start = datetime.fromisoformat(iso_start)
    except (TypeError, ValueError):
        return None
    suffix = "th" if 11 <= start.day <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(start.day % 10, "th")
    return f"{start:%A, %B} {start.day}{suffix} at {start:%I:%M %p}".replace(" 0", " ")
