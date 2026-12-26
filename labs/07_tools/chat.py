r"""
Stage 7, script 1: chat with the receptionist by typing, and watch it use tools.

Every tool the brain asks for is shown as a [tool] line, with what came back.
Birth dates are hidden in those lines.

Needs the clinic database and API running:
    docker compose up -d
    .venv\Scripts\python -m uvicorn clinic.api:app --port 8000

How to run (from the My-Project folder, in another terminal):
    .venv\Scripts\python labs\07_tools\chat.py

Things to try (test patients are in clinic/seed.py):
    "Does Doctor Wong have anything on Monday morning?"
    "I'm John Doe, born May 15th, 1985. What appointments do I have?"
    "Can you move it to 11 instead?"
    "What appointments does Jane Smith have?"        <- it must refuse
Type "quit" to stop.
"""


from openai import APIError

from voicebot.llm import Brain
from voicebot.prompts import GREETING
from voicebot.tools import ClinicTools, describe_tool_call


def main() -> None:
    # Replies can contain characters like a non-breaking hyphen, which Windows' console
    # can't print when the output goes through a pipe. UTF-8 can print anything.
    sys.stdout.reconfigure(encoding="utf-8")
    tools = ClinicTools.connect()
    brain = Brain(tools=tools, on_tool=lambda *call: print(f"\n  {describe_tool_call(*call)}"))
    tools.start_call()
    brain.reset()  # fresh conversation with today's doctor list
    brain.history.append({"role": "assistant", "content": GREETING})
    print(f"Receptionist: {GREETING}")

    try:
        while True:
            try:
                text = input("\nYou: ").strip()
            except (KeyboardInterrupt, EOFError):
                break
            if text.lower() in ("quit", "exit"):
                break
            if not text:
                continue
            print("Receptionist: ", end="", flush=True)
            try:
                for piece in brain.stream_reply(text):
                    print(piece, end="", flush=True)
            except APIError as error:
                print(f"\n(The brain had a problem: {error})")
                # Record what the caller heard. Tool results from this turn are kept.
                brain.history.append({"role": "assistant", "content": "Sorry, I had a problem. Could you say that again?"})
                continue
            print(f"\n  [{brain.timing.total:.2f} s | {brain.model_used}]")
    finally:
        tools.end_call()  # the call token stops working
        print("\nCall ended.")


if __name__ == "__main__":
    main()
