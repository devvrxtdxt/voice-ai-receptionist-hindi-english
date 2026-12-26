"""
Putting streamed tool requests back together (ToolRequests in voicebot/llm.py),
and the prompt's doctor list. No LLM needed: we fake the streamed pieces.
"""

from types import SimpleNamespace

from voicebot.llm import ToolRequests
from voicebot.prompts import days_text, system_prompt


def piece(index, id=None, name=None, arguments=None):
    """One streamed fragment of a tool request, shaped like the OpenAI client's."""
    return SimpleNamespace(index=index, id=id, function=SimpleNamespace(name=name, arguments=arguments))


def test_arguments_arriving_in_pieces_are_joined():
    requests = ToolRequests()
    requests.add([piece(0, id="call_a", name="check_availability", arguments="")])
    requests.add([piece(0, arguments='{"doctor_id": 2, ')])
    requests.add([piece(0, arguments='"date": "2026-12-28"}')])
    assert requests.finished() == [{"id": "call_a", "name": "check_availability",
                                    "arguments": '{"doctor_id": 2, "date": "2026-12-28"}'}]


def test_two_tools_at_once_stay_separate_and_in_order():
    requests = ToolRequests()
    requests.add([piece(1, id="b", name="check_availability", arguments="{}"),
                  piece(0, id="a", name="verify_identity", arguments="{}")])
    assert [c["name"] for c in requests.finished()] == ["verify_identity", "check_availability"]


def test_missing_ids_and_arguments_get_safe_defaults():
    requests = ToolRequests()
    requests.add([piece(0, name="list_my_appointments")])
    message = requests.as_message("")
    assert message["content"] is None
    assert message["tool_calls"][0]["id"] == "call_0"
    assert message["tool_calls"][0]["function"]["arguments"] == "{}"


def test_no_requests_is_falsy():
    assert not ToolRequests()


def test_days_are_said_naturally():
    assert days_text(["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]) == "Monday to Friday"
    assert days_text(["Monday", "Wednesday", "Friday"]) == "Monday, Wednesday and Friday"
    assert days_text(["Tuesday", "Thursday"]) == "Tuesday and Thursday"


def test_prompt_has_a_two_week_calendar():
    from datetime import datetime
    prompt = system_prompt(now=datetime(2026, 12, 25, 9, 0), doctors=[])
    assert "Fri 2026-12-25 (today)" in prompt and "Fri 2027-01-01" in prompt  # no date maths needed


def test_prompt_lists_doctors_from_the_api():
    doctors = [{"id": 7, "name": "Dr. A", "specialty": "Cardiology", "working_days": ["Tuesday"], "hours": "9:00 AM to 1:00 PM"}]
    prompt = system_prompt(doctors=doctors)
    assert "- Dr. A (id 7), Cardiology: Tuesday, 9:00 AM to 1:00 PM" in prompt
    assert "verify_identity" in prompt and "cannot look up" not in prompt
    assert "cannot look up" in system_prompt()  # without tools: the Stage 4 rules
