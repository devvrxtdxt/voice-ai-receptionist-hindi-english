r"""
The voice server (Stage 8): serves the call page and runs one Pipecat pipeline per call.

Two services now work together:
    clinic API   (port 8000): appointments, identity, audit   - clinic/api.py
    voice server (port 8001): the call page and live audio     - this file
The voice server is just another client of the clinic API, through the brain's tools.

Run (with the database and clinic API running, see README):
    .venv\Scripts\python -m uvicorn voicebot.server:app --port 8001
Then open http://127.0.0.1:8001 in Chrome or Edge and press Call.

Settings (environment variables):
    CLINIC_API_URL  where the clinic API is (default http://127.0.0.1:8000)
    MAX_CALLS       how many calls at once before new callers hear "lines busy" (default 3)
    EARS            "cloud" (default): Whisper on Groq, for Hindi, English and Hinglish
                    "local": the laptop's English-only Whisper; audio never leaves the laptop
"""

import asyncio
import os
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, WebSocket
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from loguru import logger
from pipecat.frames.frames import OutputTransportMessageUrgentFrame, TTSSpeakFrame
from pipecat.pipeline.runner import PipelineRunner

from voicebot.llm import Brain
from voicebot.cloud_stt import CloudSpeechToText, speech_hint
from voicebot.config import load_settings
from voicebot.prompts import BILINGUAL_GREETING as GREETING
from voicebot.realtime import build_call
from voicebot.stt import SpeechToText
from voicebot.tools import DEFAULT_API, ClinicTools
from voicebot.tts import HINDI_VOICE, TextToSpeech

CLINIC_API = os.getenv("CLINIC_API_URL", DEFAULT_API)
# Stage 9 measured this laptop: every call shares one set of ears (Whisper on the CPU), and
# each extra caller speaking at the same moment added about a second of silence for everyone
# (1 call: 2.8 s, 3 calls: 4.9 s at worst). So beyond this many calls, new callers are told
# the lines are busy, instead of making everyone wait. A bigger machine can raise it.
MAX_CALLS = int(os.getenv("MAX_CALLS", "3"))
EARS = os.getenv("EARS", "cloud")
BUSY = "All our lines are busy right now. Please try again in a few minutes."
STATIC = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    # The slow parts load ONCE, when the server starts, and every call shares them.
    # (Loading per call would add seconds of silence at the start of every call.)
    logger.info("Loading the ears and the mouth...")
    laptop_ears = await asyncio.to_thread(SpeechToText)
    # Cloud ears understand Hindi; the laptop's ears stay loaded as their fallback.
    app.state.ears = CloudSpeechToText(load_settings(), fallback=laptop_ears) if EARS == "cloud" else laptop_ears
    app.state.mouths = {"en": await asyncio.to_thread(TextToSpeech),
                        "hi": await asyncio.to_thread(TextToSpeech, HINDI_VOICE)}
    app.state.active_calls = 0
    logger.info(f"Ready for up to {MAX_CALLS} calls at once ({EARS} ears): open http://127.0.0.1:8001")
    yield


app = FastAPI(title="Riverside Clinic voice server", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")  # the call page's CSS and JavaScript


@app.get("/")
def call_page() -> FileResponse:
    return FileResponse(STATIC / "call.html")


@app.get("/schedule")
async def schedule() -> JSONResponse:
    """
    The clinic's public schedule board, for the call page's live schedule. Fetched from
    the clinic API, so the browser only ever talks to this one server.
    """
    try:
        async with httpx.AsyncClient(base_url=CLINIC_API, timeout=5) as http:
            response = await http.get("/schedule", params={"days": 6})
            response.raise_for_status()
            return JSONResponse(response.json())
    except httpx.HTTPError:
        return JSONResponse({"error": "The clinic system isn't reachable."}, status_code=503)


@app.get("/health")
def health() -> dict:
    """For monitoring (and Docker's health check): is it up, and how busy is it?"""
    return {"status": "ok", "active_calls": app.state.active_calls, "max_calls": MAX_CALLS}


@app.websocket("/ws")
async def call(websocket: WebSocket) -> None:
    """One phone call: one WebSocket, one brain, one call session with the clinic."""
    await websocket.accept()
    call_id = uuid.uuid4().hex[:6]  # a short name for this call in the logs

    # Admission control: say "busy" to one caller rather than make every caller wait.
    # No lock is needed: asyncio only switches between calls at an "await", and there's
    # none between this check and the "+= 1" below, so two calls can't both squeeze in.
    if app.state.active_calls >= MAX_CALLS:
        logger.warning(f"Call {call_id} refused: all {MAX_CALLS} lines busy")
        await websocket.send_json({"type": "error", "text": BUSY})
        await websocket.close()
        return
    app.state.active_calls += 1
    started = time.monotonic()
    logger.info(f"Call {call_id} started ({app.state.active_calls}/{MAX_CALLS} lines in use)")
    try:
        await run_call(websocket)
    finally:
        app.state.active_calls -= 1
        logger.info(f"Call {call_id} ended after {time.monotonic() - started:.0f} s "
                    f"({app.state.active_calls}/{MAX_CALLS} lines in use)")


async def run_call(websocket: WebSocket) -> None:
    """Run one call's pipeline until the caller hangs up."""
    tools = ClinicTools(CLINIC_API)
    try:
        brain = await asyncio.to_thread(Brain, tools=tools)  # fetches today's doctor list from the clinic API
        doctors = await asyncio.to_thread(tools.doctors)
        hint = speech_hint([d["name"] for d in doctors])  # so the ears expect these names
    except httpx.HTTPError:
        await websocket.send_json({"type": "error", "text": "The clinic system isn't running. Start the database "
                                                            "and the clinic API first (see README)."})
        await websocket.close()
        return

    task, transport, brain_processor = build_call(websocket, app.state.ears, app.state.mouths, brain, hint)

    @transport.event_handler("on_client_connected")
    async def greet(_transport, _client):
        await asyncio.to_thread(tools.start_call)  # a fresh, unverified call session
        brain.history.append({"role": "assistant", "content": GREETING})
        await task.queue_frames([OutputTransportMessageUrgentFrame(message={"type": "bot", "text": GREETING}),
                                 TTSSpeakFrame(GREETING)])

    @transport.event_handler("on_client_disconnected")
    async def hang_up(_transport, _client):
        await asyncio.to_thread(tools.end_call)  # the call token (and any verified identity) stops working
        await task.cancel()

    # handle_sigint=False: uvicorn owns Ctrl+C, not this one call.
    await PipelineRunner(handle_sigint=False).run(task)
