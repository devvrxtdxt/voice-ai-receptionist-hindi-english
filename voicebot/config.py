"""
Settings, read from the private .env file in the project folder.

Secrets (like the API key) live in .env, never in code: code gets shared and
saved by git, and .gitignore keeps .env out of git.
"""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PLACEHOLDER_KEY = "paste-your-groq-key-here"

# Models in order of preference. If one is gone or has hit its free limit, the
# brain uses the next. Measured Dec 2026:
# - Chat only (Stage 4): qwen was fastest (~0.3 s to first sentence vs ~0.5 s).
# - With tools (Stage 7): asked to verify a caller, gpt-oss-120b and gpt-oss-20b
#   called the tool 3/3 times; qwen only 1-2/3. The other times it just SAID
#   "I'll verify that now" and did nothing. Reliability beats a tenth of a second,
#   so qwen (also only a Groq "preview" model) is now the last resort.
DEFAULT_MODELS = "openai/gpt-oss-120b,openai/gpt-oss-20b,qwen/qwen3.8-27b"


@dataclass(frozen=True)
class Settings:
    api_key: str
    base_url: str
    models: tuple[str, ...]  # first choice first


def load_settings() -> Settings:
    """Read .env and return the settings, with a clear message if the key is missing."""
    # load_dotenv copies each NAME=value line from .env into the process's
    # environment variables, unless that variable is already set.
    load_dotenv(PROJECT_ROOT / ".env")
    key = os.getenv("LLM_API_KEY", "").strip()
    if not key or key == PLACEHOLDER_KEY:
        raise SystemExit(
            "No API key yet. Open the .env file in the My-Project folder, put your Groq key\n"
            "after LLM_API_KEY= (it starts with gsk_), and save it."
        )
    models = os.getenv("LLM_MODEL", DEFAULT_MODELS)  # one name, or several separated by commas
    return Settings(
        api_key=key,
        base_url=os.getenv("LLM_BASE_URL", "https://api.groq.com/openai/v1"),
        models=tuple(name.strip() for name in models.split(",") if name.strip()),
    )
