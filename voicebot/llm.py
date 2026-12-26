"""
The "brain": a large language model (LLM) running on Groq's servers.

How a chat with an LLM works:
- The conversation is a list of messages, each with a role:
    system    = the instructions (prompts.py)
    user      = what the caller said
    assistant = what the brain said (or a request to use tools)
    tool      = a tool's result, handed back to the brain
- The model has NO memory between requests. Every time, we send the WHOLE
  conversation so far, and it writes the next assistant message.
- It writes one token (a word or piece of a word) at a time. With streaming,
  we receive each piece as soon as it's written.

Tool calling (Stage 7): instead of (or as well as) text, the model can ask for a
tool, like "check_availability(doctor_id=2, date=2026-12-28)". We run it, add the
result to the conversation, and ask the model to continue. That can repeat a
few times in one turn: verify, check availability, then answer.

Groq uses the "OpenAI format", so we use OpenAI's Python client pointed at Groq.
"""

import json
import re
import time
from dataclasses import dataclass, field
from typing import Callable, Iterator

from openai import APIConnectionError, InternalServerError, NotFoundError, OpenAI, RateLimitError

from voicebot.config import Settings, load_settings
from voicebot.prompts import system_prompt
from voicebot.tools import ClinicTools

# Errors where a different model might work: the model is gone (404), its free
# limit is used up (429), the server had a problem (5xx), or it didn't answer.
# A wrong API key (401) is NOT here: another model wouldn't fix that.
TRY_NEXT_MODEL = (NotFoundError, RateLimitError, InternalServerError, APIConnectionError)

MAX_TOOL_ROUNDS = 4  # stop a confused model from calling tools forever
GIVE_UP = "Sorry, I couldn't finish that. Could you say it another way?"


def model_options(model: str) -> dict:
    """
    Settings that only some models understand.

    gpt-oss models are "reasoning" models: they write hidden thinking before the
    answer. More thinking means more silence on the phone. Measured: 0.97 s to
    the first word normally, 0.64 s with reasoning_effort="low", same answer.
    (The thinking comes back in a separate field, so it's never spoken.)
    """
    if model.startswith("openai/gpt-oss"):
        return {"reasoning_effort": "low"}
    if model.startswith("qwen/"):
        # qwen once spoke its private thinking out loud, then a "</think>" tag,
        # then its answer. This Groq setting removes the thinking at the source.
        # (It isn't a standard OpenAI setting, so it goes in "extra_body".)
        return {"extra_body": {"reasoning_format": "hidden"}}
    return {}


def strip_thinking(text: str) -> str:
    """Safety net: remove any private "thinking" that still slipped into a reply."""
    text = re.sub(r"<think>.*?(</think>|$)", "", text, flags=re.DOTALL)  # <think> ... </think>
    if "</think>" in text:  # a closing tag on its own: everything before it was thinking
        text = text.rsplit("</think>", 1)[1]
    return text.strip()


class ToolRequests:
    """
    Puts streamed tool requests back together.

    When streaming, a tool request arrives in pieces: the tool's name and an id
    first, then its arguments a few characters at a time. Pieces of the same
    request share an "index" (the model can ask for several tools at once).
    """

    def __init__(self) -> None:
        self.calls: dict[int, dict] = {}

    def add(self, pieces) -> None:
        for piece in pieces:
            call = self.calls.setdefault(piece.index, {"id": "", "name": "", "arguments": ""})
            if piece.id:
                call["id"] = piece.id
            if piece.function and piece.function.name:
                call["name"] += piece.function.name
            if piece.function and piece.function.arguments:
                call["arguments"] += piece.function.arguments

    def __bool__(self) -> bool:
        return bool(self.calls)

    def finished(self) -> list[dict]:
        """The complete requests, in order. Every request gets an id to match its result to."""
        done = []
        for index in sorted(self.calls):
            call = self.calls[index]
            call["id"] = call["id"] or f"call_{index}"
            call["arguments"] = call["arguments"] or "{}"
            done.append(call)
        return done

    def as_message(self, text: str) -> dict:
        """The brain's turn, as it goes into the history: any words, plus the tool requests."""
        return {
            "role": "assistant",
            "content": text or None,
            "tool_calls": [
                {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["arguments"]}}
                for c in self.finished()
            ],
        }


@dataclass
class ReplyTiming:
    """How long the last reply took. For a voice bot, first_token matters most."""

    first_token: float = 0.0  # seconds until the first words were ready to speak
    total: float = 0.0        # seconds until the reply was complete


@dataclass
class Brain:
    settings: Settings = field(default_factory=load_settings)
    tools: ClinicTools | None = None  # without tools, the brain can only talk (Stage 4)
    on_tool: Callable[[str, str, dict], None] | None = None  # called after each tool runs (for showing it)
    temperature: float = 0.3   # 0 = most predictable, 1+ = more varied. Low suits a receptionist.
    max_tokens: int = 200      # a cap on reply length, which also saves free-plan tokens
    history: list[dict] = field(default_factory=list)
    timing: ReplyTiming = field(default_factory=ReplyTiming)
    model_used: str = ""       # which model wrote the last reply

    def __post_init__(self) -> None:
        # max_retries=0: the client would normally wait and retry on errors, and on
        # "too many requests" Groq can ask it to wait up to a minute. A caller on the
        # phone can't wait that long, so we fail fast and try the next model instead.
        # timeout=15: give up on a request that hangs.
        self.client = OpenAI(api_key=self.settings.api_key, base_url=self.settings.base_url,
                             max_retries=0, timeout=15)
        self.reset()

    def reset(self) -> None:
        """Start a new conversation: just the instructions (with today's doctor list, if we have tools)."""
        doctors = self.tools.doctors() if self.tools else None
        self.history = [{"role": "system", "content": system_prompt(doctors=doctors)}]

    def warm_up(self) -> None:
        """
        Open the connection to the server now, at startup. The first request on a new
        connection has to do a secure "handshake" first, which adds a delay. The
        client keeps the connection open afterwards, so later requests skip it.
        Listing models is free and doesn't use any chat allowance.
        """
        self.client.models.list()

    def stream_reply(self, user_text: str) -> Iterator[str]:
        """
        Send what the caller said and yield the reply. If the brain asks for tools,
        run them and let it continue, until it gives a normal reply. Everything is
        added to the history, so the next turn remembers it.
        """
        self.history.append({"role": "user", "content": user_text})
        if self.tools is not None and hasattr(self.tools, "caller_spoke"):
            self.tools.caller_spoke()  # the confirmation rule counts caller turns (tools.py)
        yield from self._run_turn(undo_from=len(self.history) - 1)

    def resume(self) -> Iterator[str]:
        """
        Finish a turn that an error cut off AFTER its tools had run. Their results
        are still in the history (those actions really happened), so the brain just
        carries on from there, and nothing is done twice.
        """
        yield from self._run_turn(undo_from=len(self.history))

    @property
    def needs_resume(self) -> bool:
        """True if the last turn stopped after running tools but before replying."""
        return bool(self.history) and self.history[-1]["role"] == "tool"

    def _run_turn(self, undo_from: int) -> Iterator[str]:
        start = time.perf_counter()
        self.timing = ReplyTiming()
        try:
            for _round in range(MAX_TOOL_ROUNDS + 1):
                text, requests = yield from self._one_round(start)

                if not requests:  # a normal reply: this turn is done
                    reply = text if self.tools is None else strip_thinking(text)
                    self.history.append({"role": "assistant", "content": reply})
                    if self.tools is not None and reply:  # (without tools it was already streamed)
                        self.timing.first_token = time.perf_counter() - start
                        yield reply
                    break

                # The brain asked for tools. Any words it wrote first are NOT spoken
                # (see _one_round), so they aren't recorded as said either.
                self.history.append(requests.as_message(""))
                for call in requests.finished():
                    result = self.tools.run(call["name"], call["arguments"]) if self.tools else {"error": "No tools."}
                    if self.on_tool:
                        self.on_tool(call["name"], call["arguments"], result)
                    self.history.append({"role": "tool", "tool_call_id": call["id"], "content": json.dumps(result)})
                    # This action really happened (maybe a booking!), so an error after
                    # this point must never undo it from the history. Otherwise a retry
                    # would run it again: that's how the bot once told a caller their
                    # move "couldn't be found" after it had already moved it.
                    undo_from = len(self.history)
            else:
                # Still asking for tools after MAX_TOOL_ROUNDS: stop rather than loop forever.
                self.history.append({"role": "assistant", "content": GIVE_UP})
                yield GIVE_UP
        except Exception:
            # Undo only what didn't really happen (this turn's words, not tool results).
            del self.history[undo_from:]
            raise
        self.timing.total = time.perf_counter() - start

    def _one_round(self, start: float):
        """
        Ask the model once. Returns (text, tool requests).

        Without tools (Stage 4), text pieces are passed on the moment they arrive.
        With tools, the whole round is collected before any of it is spoken: when a
        round ends with a tool request, the words written first are often wrong or
        repeated. One model asked a caller for their birth date, then read out their
        appointment in the same breath. Groq writes a short reply in a fraction of a
        second, so waiting for the end of the round costs little.
        """
        live = self.tools is None
        pieces, requests = [], ToolRequests()
        for chunk in self._start_stream():
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            if delta.content:
                pieces.append(delta.content)
                if live:
                    if not self.timing.first_token:
                        self.timing.first_token = time.perf_counter() - start
                    yield delta.content
            if delta.tool_calls:
                requests.add(delta.tool_calls)
        return "".join(pieces), requests

    def reply(self, user_text: str) -> str:
        """Same as stream_reply, but wait for the whole reply."""
        return "".join(self.stream_reply(user_text))

    def _start_stream(self):
        """
        Ask the first model in the list. If it fails in a way another model might
        not (see TRY_NEXT_MODEL), ask the next one right away. Other errors, like
        a wrong key, are raised straight away.
        """
        extra = {"tools": self.tools.schemas} if self.tools else {}
        last_error = None
        for model in self.settings.models:
            try:
                stream = self.client.chat.completions.create(
                    model=model,
                    messages=self.history,   # the WHOLE conversation, every time
                    temperature=self.temperature,
                    max_tokens=self.max_tokens,
                    stream=True,
                    **extra,
                    **model_options(model),
                )
                self.model_used = model
                return stream
            except TRY_NEXT_MODEL as error:
                last_error = error  # try the next model
        raise last_error
