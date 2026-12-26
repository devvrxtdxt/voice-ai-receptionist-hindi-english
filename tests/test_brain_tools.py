"""
How the brain handles tool rounds (voicebot/llm.py), with a FAKE model, so the
tests are fast, free and always behave the same. Each test reproduces a bug
found in the scripted calls (labs/07_tools/scenarios.py).
"""

from types import SimpleNamespace

import pytest

from voicebot.config import Settings
from voicebot.llm import Brain, strip_thinking


def chunk(content=None, tool_calls=None):
    """One streamed piece, shaped like the OpenAI client's."""
    return SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=content, tool_calls=tool_calls))])


def tool_request(name, arguments="{}", id="call_1"):
    return chunk(tool_calls=[SimpleNamespace(index=0, id=id, function=SimpleNamespace(name=name, arguments=arguments))])


class FakeModel:
    """Plays back a script: each entry is one round's chunks, or an error to raise."""

    def __init__(self, script):
        self.script = list(script)
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **_kwargs):
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return iter(step)


class FakeTools:
    schemas: list = []

    def __init__(self):
        self.ran = []

    def doctors(self):
        return []

    def run(self, name, arguments):
        self.ran.append(name)
        return {"done": True}


def make_brain(script, tools=True):
    tools = FakeTools() if tools else None
    brain = Brain(settings=Settings("fake-key", "http://localhost", ("fake-model",)), tools=tools)
    brain.client = FakeModel(script)
    return brain, tools


def test_words_written_before_a_tool_request_are_not_spoken():
    brain, tools = make_brain([
        [chunk("Could you confirm your birth date?"), tool_request("list_my_appointments")],
        [chunk("You're seeing "), chunk("Dr. Kim on Tuesday.")],
    ])
    assert list(brain.stream_reply("I need to move my appointment")) == ["You're seeing Dr. Kim on Tuesday."]
    assert tools.ran == ["list_my_appointments"]
    assert [m["role"] for m in brain.history] == ["system", "user", "assistant", "tool", "assistant"]
    assert brain.history[2]["content"] is None  # the unspoken words aren't recorded as said


def test_an_error_after_a_tool_ran_never_runs_it_twice():
    brain, tools = make_brain([
        [tool_request("reschedule_appointment")],
        RuntimeError("free plan limit reached"),       # the reply after the tool fails...
        [chunk("Your appointment is moved.")],
    ])
    with pytest.raises(RuntimeError):
        list(brain.stream_reply("Yes, please move it."))
    assert brain.needs_resume and tools.ran == ["reschedule_appointment"]  # the result is kept

    assert list(brain.resume()) == ["Your appointment is moved."]
    assert tools.ran == ["reschedule_appointment"]  # ...and resuming did NOT reschedule again


def test_an_error_before_any_tool_undoes_the_whole_turn():
    brain, _ = make_brain([RuntimeError("no connection")])
    with pytest.raises(RuntimeError):
        list(brain.stream_reply("Hello?"))
    assert [m["role"] for m in brain.history] == ["system"]  # as if it never happened
    assert not brain.needs_resume


def test_leaked_thinking_is_removed():
    brain, _ = make_brain([[chunk("I'm checking the times now. </think>\n\nWould 11 AM work?")]])
    assert list(brain.stream_reply("Any time on Friday?")) == ["Would 11 AM work?"]


def test_without_tools_words_still_stream_live():
    brain, _ = make_brain([[chunk("Hel"), chunk("lo!")]], tools=False)
    assert list(brain.stream_reply("Hi")) == ["Hel", "lo!"]


@pytest.mark.parametrize("raw, clean", [
    ("<think>plan the reply</think>Hello there.", "Hello there."),
    ("draft text </think> Final answer.", "Final answer."),
    ("<think>never closed", ""),
    ("Nothing to remove.", "Nothing to remove."),
])
def test_strip_thinking(raw, clean):
    assert strip_thinking(raw) == clean
