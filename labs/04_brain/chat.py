r"""
Stage 4, script 2: chat with the receptionist by typing.

The reply appears piece by piece as the brain writes it. After each reply you
see how long the first piece and the first whole sentence took (what a caller
would wait for), and how many messages were sent: the brain has no memory, so
the whole conversation goes along every time.

Type "history" to see the conversation, "reset" to start over, "quit" to stop.

How to run (from the My-Project folder):
    .venv\Scripts\python labs\04_brain\chat.py
"""

import time

from openai import APIError

from voicebot.llm import Brain
from voicebot.prompts import GREETING
from voicebot.sentences import SentenceSplitter


def main() -> None:
    brain = Brain()
    print(f"Models, in order of preference: {', '.join(brain.settings.models)}\n")
    print(f"Receptionist: {GREETING}")
    brain.history.append({"role": "assistant", "content": GREETING})

    while True:
        try:
            text = input("\nYou: ").strip()
        except (KeyboardInterrupt, EOFError):
            text = "quit"
        if text.lower() in ("quit", "exit"):
            print("Bye!")
            return
        if text.lower() == "reset":
            brain.reset()
            print("(Started a new conversation.)")
            continue
        if text.lower() == "history":
            for message in brain.history:
                print(f"  [{message['role']}] {message['content'][:100]}")
            continue
        if not text:
            continue

        messages_sent = len(brain.history) + 1
        splitter = SentenceSplitter()
        first_sentence = None
        start = time.perf_counter()

        print("Receptionist: ", end="", flush=True)
        try:
            for piece in brain.stream_reply(text):
                print(piece, end="", flush=True)  # show each piece the moment it arrives
                if splitter.feed(piece) and first_sentence is None:
                    first_sentence = time.perf_counter() - start
        except APIError as error:
            print(f"\n(The brain had a problem: {error})")
            continue
        if first_sentence is None:  # the whole reply was one sentence
            first_sentence = brain.timing.total

        print(f"\n  [first piece {brain.timing.first_token:.2f} s | first sentence {first_sentence:.2f} s"
              f" | whole reply {brain.timing.total:.2f} s | {messages_sent} messages sent | {brain.model_used}]")


if __name__ == "__main__":
    main()
