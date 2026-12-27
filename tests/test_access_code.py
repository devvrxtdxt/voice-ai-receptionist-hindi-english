"""
The public demo's lock: with ACCESS_CODE set, a call only starts after the right code.
(No models are loaded: these tests never start a real call.)
"""

import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from voicebot import server

CODE = "open-sesame"


@pytest.fixture
def locked(monkeypatch):
    monkeypatch.setattr(server, "ACCESS_CODE", CODE)
    monkeypatch.setattr(server, "WRONG_CODE_DELAY", 0)  # don't make the tests wait
    server.app.state.active_calls = 0


class FirstMessage:
    """Stands in for a WebSocket whose first message is `message`."""

    def __init__(self, message: dict):
        self.message = message

    async def receive(self) -> dict:
        return self.message


def hello(code) -> dict:
    return {"type": "websocket.receive", "text": json.dumps({"type": "hello", "code": code})}


def test_the_right_code_lets_the_call_in(locked):
    assert asyncio.run(server.has_access_code(FirstMessage(hello(CODE))))


@pytest.mark.parametrize("message", [
    hello("open-sesame!"),                                     # wrong code
    hello(""),                                                 # empty box
    {"type": "websocket.receive", "bytes": b"\x00\x01"},       # audio first, no hello
    {"type": "websocket.receive", "text": "open-sesame"},      # not JSON
    {"type": "websocket.receive", "text": '["open-sesame"]'},  # JSON, but not an object
    {"type": "websocket.disconnect", "code": 1000},            # hung up straight away
], ids=["wrong", "empty", "audio", "not-json", "list", "gone"])
def test_anything_else_is_refused(locked, message):
    assert not asyncio.run(server.has_access_code(FirstMessage(message)))


def test_no_hello_in_time_is_refused(locked, monkeypatch):
    monkeypatch.setattr(server, "HELLO_TIMEOUT", 0.05)

    class Silent:
        async def receive(self):
            await asyncio.sleep(10)

    assert not asyncio.run(server.has_access_code(Silent()))


def test_a_wrong_code_gets_a_clear_message_and_the_line_closes(locked):
    with TestClient(server.app).websocket_connect("/ws") as ws:
        ws.send_json({"type": "hello", "code": "guess"})
        assert ws.receive_json() == {"type": "error", "text": server.WRONG_CODE, "reason": "access_code"}
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
    assert closed.value.code == 1008
    assert server.app.state.active_calls == 0  # a refused caller never takes up a line


def test_health_tells_the_page_whether_to_ask_for_a_code(locked, monkeypatch):
    client = TestClient(server.app)
    assert client.get("/health").json()["needs_code"] is True
    monkeypatch.setattr(server, "ACCESS_CODE", "")
    assert client.get("/health").json()["needs_code"] is False
