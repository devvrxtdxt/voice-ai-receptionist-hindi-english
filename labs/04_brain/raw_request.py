r"""
Stage 4, script 1: what an API call to an LLM really is.

No libraries hiding anything: just Python's built-in web request tool. You'll
see the address, the headers (with your key hidden), the JSON we send, and the
JSON that comes back, including how many tokens it used.

How to run (from the My-Project folder):
    .venv\Scripts\python labs\04_brain\raw_request.py
    .venv\Scripts\python labs\04_brain\raw_request.py "What are your opening hours?"
"""

import json
import sys
import time
import urllib.error
import urllib.request

from voicebot.config import load_settings


def main() -> None:
    question = sys.argv[1] if len(sys.argv) > 1 else "Hi, do you have any appointments on Monday?"
    settings = load_settings()

    # 1. Where the request goes: the service's address + the "chat completions" endpoint.
    url = settings.base_url.rstrip("/") + "/chat/completions"

    # 2. The body: which model, and the conversation so far (as JSON).
    body = {
        "model": settings.models[0],  # your first-choice model from .env
        "messages": [
            {"role": "system", "content": "You are a friendly clinic receptionist. Answer in one short sentence."},
            {"role": "user", "content": question},
        ],
        "temperature": 0.3,
        "max_tokens": 100,
    }

    # 3. The headers: what kind of data we send, and the key that proves who we are.
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {settings.api_key}",
        "User-Agent": "voice-assistant-learning/1.0",
    }

    print(f"POST {url}\n")
    print("Headers:")
    for name, value in headers.items():
        shown = "Bearer gsk_...(hidden)" if name == "Authorization" else value
        print(f"  {name}: {shown}")
    print("\nBody we send:")
    print(json.dumps(body, indent=2))

    request = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
    start = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            answer = json.loads(response.read())
    except urllib.error.HTTPError as error:
        # 401 = bad key, 429 = too many requests (free plan limit), 404 = wrong model name
        raise SystemExit(f"\nThe service said no: HTTP {error.code}\n{error.read().decode()}")
    seconds = time.perf_counter() - start

    print(f"\nWhat came back ({seconds:.2f} s):")
    print(json.dumps(answer, indent=2))

    usage = answer.get("usage", {})
    print(f'\nThe reply: "{answer["choices"][0]["message"]["content"]}"')
    print(f"Tokens: {usage.get('prompt_tokens')} sent + {usage.get('completion_tokens')} written"
          f" = {usage.get('total_tokens')} total")


if __name__ == "__main__":
    main()
