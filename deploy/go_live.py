r"""
Stage 14: put the demo live from this laptop, and print its public link.

    .venv\Scripts\python deploy\go_live.py

It starts two containers (docker-compose.yml, "live" profile): the whole app in one box
(deploy/Dockerfile) and a free Cloudflare tunnel that gives it a public https link.

Before the first time: Docker Desktop running, and a line in .env with the code people
must type before they can call:  DEMO_ACCESS_CODE=<a code you choose>
Stop it with:  docker compose stop demo tunnel

The link works only while this laptop is on and the containers run, and it changes on
every start (that's the price of "free, no account").
"""

import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from dotenv import dotenv_values

PROJECT = Path(__file__).resolve().parents[1]
LINK = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")


def compose(*args: str) -> str:
    """Run one "docker compose --profile live ..." command and return what it printed."""
    result = subprocess.run(["docker", "compose", "--profile", "live", *args], cwd=PROJECT,
                            capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode != 0:
        sys.exit(f"docker compose {' '.join(args)} failed:\n{result.stderr.strip()}")
    return result.stdout + result.stderr


def wait_for_link(timeout: float = 60) -> str:
    """cloudflared prints its random address in its log once Cloudflare has handed it out."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        found = LINK.findall(compose("logs", "tunnel"))
        if found:
            return found[-1]
        time.sleep(1)
    sys.exit("The tunnel didn't get an address. See: docker compose logs tunnel")


def wait_until_reachable(link: str, timeout: float = 90) -> None:
    """A brand-new address takes a few seconds to work everywhere on the internet."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"{link}/health", timeout=5) as response:
                if response.status == 200:
                    return
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            pass
        time.sleep(2)
    sys.exit(f"The demo didn't answer at {link} yet. Try opening it in a minute, or see: docker compose logs")


def main() -> None:
    # Only checks that the code is there (in .env, or set in the shell); it's never printed.
    if not (os.getenv("DEMO_ACCESS_CODE") or dotenv_values(PROJECT / ".env").get("DEMO_ACCESS_CODE") or "").strip():
        sys.exit("First add a line to .env:  DEMO_ACCESS_CODE=<a code you choose>\n"
                 "Without it, anyone with the link could use up your Groq free quota.")

    print("Starting the demo (the first build takes a few minutes; later starts take ~30 s)...")
    compose("up", "-d", "--build", "--wait", "demo")  # --wait: until its health check passes
    print("Opening the tunnel...")
    # A fresh tunnel container, so its log holds only the new address ("--no-deps": leave the
    # demo, which is already up, alone).
    compose("up", "-d", "--no-deps", "--force-recreate", "tunnel")
    link = wait_for_link()
    wait_until_reachable(link)

    print(f"\nThe demo is live:  {link}\n")
    print("Share the link and your access code. It works while this laptop is on.")
    print("Stop it:           docker compose stop demo tunnel")


if __name__ == "__main__":
    main()
