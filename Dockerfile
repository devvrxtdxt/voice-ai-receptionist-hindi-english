# The recipe for the app's Docker IMAGE: a sealed box with Linux, Python, our libraries,
# the AI models and our code. One image serves both services; docker-compose.yml picks
# which program each container runs (the clinic API or the voice server).
#
# Build and start everything:   docker compose --profile app up -d --build
#
# Each line below is a "layer". Docker caches layers and rebuilds only from the first
# line whose inputs changed, so the slow, rarely-changing steps come first.

FROM python:3.11-slim

# Python inside a container: print logs immediately, skip .pyc files and pip's cache.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# 1. The libraries (slow: a few minutes). Only requirements.txt is copied first, so this
#    layer is reused from the cache whenever just our code changed.
COPY requirements.txt .
RUN pip install -r requirements.txt

# 2. Run as an ordinary user from here on, not as root (the all-powerful admin). If someone
#    ever broke into the app, they'd find themselves with almost no rights.
RUN useradd --create-home app
USER app

# 3. The AI models, downloaded NOW, at build time, so the image is complete: a container
#    starts without the model sites, and every container runs exactly the same models.
#    (The same model names as voicebot/stt.py, voicebot/tts.py and clinic/knowledge.py: the
#    laptop's English Whisper, the English and Hindi voices, and the knowledge base's
#    embedding model from Stage 13.)
RUN python -c "from faster_whisper import WhisperModel; WhisperModel('base.en', device='cpu', compute_type='int8')" \
 && python -c "from pathlib import Path; from piper_tts.download_voices import download_voice; \
d = Path.home() / '.cache' / 'piper-voices'; d.mkdir(parents=True); \
download_voice('en_US-lessac-medium', d); download_voice('hi_IN-priyamvada-medium', d)" \
 && python -c "from pathlib import Path; from fastembed import TextEmbedding; \
TextEmbedding('BAAI/bge-small-en-v1.5', cache_dir=str(Path.home() / '.cache' / 'fastembed'))"
# ...and never try to download anything at run time.
ENV HF_HUB_OFFLINE=1

# 4. Our code: last, because it changes most often. Rebuilding after a code change
#    starts here and takes seconds.
COPY voicebot/ voicebot/
COPY clinic/ clinic/
COPY db/ db/
COPY knowledge/ knowledge/

EXPOSE 8000 8001
# The default program: the clinic API. "0.0.0.0" = accept connections from outside the
# container (127.0.0.1 inside a container would only mean "this container itself").
CMD ["python", "-m", "uvicorn", "clinic.api:app", "--host", "0.0.0.0", "--port", "8000"]
