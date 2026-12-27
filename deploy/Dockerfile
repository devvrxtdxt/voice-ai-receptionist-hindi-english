# The PUBLIC DEMO's recipe: the whole app in ONE container.
#
# The main Dockerfile (in the project folder) makes one image that docker-compose.yml runs
# as separate containers, with the database in its own container. For a public demo, one
# self-contained box is simpler and safer: start.sh runs all three programs inside it:
#   PostgreSQL     private: only programs inside the box can reach it
#   clinic API     private too (127.0.0.1:8000)
#   voice server   the only door to the outside (port 7860), locked with an access code
# The demo's database starts fresh, with the made-up sample data, every time the box starts,
# so visitors never see or change your laptop's real clinic database, and their test
# bookings disappear on a restart.
#
# Where it runs:
#   - on this laptop, reached through a free Cloudflare tunnel: docker-compose.yml's "live"
#     profile, started by deploy/go_live.py
#   - or on Hugging Face Spaces (needs a PRO account): deploy/huggingface/publish.py

FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# 1. PostgreSQL, from Debian. (Debian would also set up a database owned by its own
#    "postgres" user; start.sh makes ours instead, so that's switched off first.)
RUN mkdir -p /etc/postgresql-common \
 && echo "create_main_cluster = false" > /etc/postgresql-common/createcluster.conf \
 && apt-get update \
 && apt-get install -y --no-install-recommends postgresql \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 2. The libraries.
COPY requirements.txt .
RUN pip install -r requirements.txt

# 3. An ordinary user, not root. (Number 1000, because Hugging Face Spaces runs as 1000.)
RUN useradd --create-home --uid 1000 app
USER app

# 4. The AI models, baked in at build time (see the main Dockerfile for why).
RUN python -c "from faster_whisper import WhisperModel; WhisperModel('base.en', device='cpu', compute_type='int8')" \
 && python -c "from pathlib import Path; from piper_tts.download_voices import download_voice; \
d = Path.home() / '.cache' / 'piper-voices'; d.mkdir(parents=True); \
download_voice('en_US-lessac-medium', d); download_voice('hi_IN-priyamvada-medium', d)" \
 && python -c "from pathlib import Path; from fastembed import TextEmbedding; \
TextEmbedding('BAAI/bge-small-en-v1.5', cache_dir=str(Path.home() / '.cache' / 'fastembed'))"
ENV HF_HUB_OFFLINE=1

# 5. Our code.
COPY voicebot/ voicebot/
COPY clinic/ clinic/
COPY db/ db/
COPY knowledge/ knowledge/
COPY deploy/start.sh start.sh

# 2 calls at once: a demo shares the laptop with everything else (and Hugging Face's basic
# machine has 2 CPUs). Each call also spends the Groq free quota, the tighter limit anyway.
ENV MAX_CALLS=2 \
    EARS=cloud
EXPOSE 7860
CMD ["bash", "start.sh"]
