#!/usr/bin/env bash
# Starts the whole demo inside ONE container (see deploy/Dockerfile for why one):
#   1. PostgreSQL, private to this container, with a new random password on every start
#   2. the clinic API, private too (127.0.0.1 = only programs inside this container)
#   3. the voice server on 0.0.0.0:7860, the container's only door to the outside
# Secrets (LLM_API_KEY, ACCESS_CODE) arrive as environment variables (from .env, or a Space's settings).
set -euo pipefail

# This box is only ever used for PUBLIC demos, so it refuses to start unlocked: without a
# code, anyone with the link could use up the Groq free quota.
if [ -z "${ACCESS_CODE:-}" ]; then
    echo "No access code. Add DEMO_ACCESS_CODE=<a code you choose> to .env (on Hugging Face: an ACCESS_CODE secret)."
    exit 1
fi

PG_BIN=$(ls -d /usr/lib/postgresql/*/bin | sort -V | tail -1)
export PGDATA=/tmp/clinic-db
export POSTGRES_USER=clinic POSTGRES_DB=clinic POSTGRES_HOST=127.0.0.1 POSTGRES_PORT=5432
# Nobody ever needs to type this password, so nobody ever gets to know it.
POSTGRES_PASSWORD=$(python -c "import secrets; print(secrets.token_urlsafe(24))")
export POSTGRES_PASSWORD
export CLINIC_API_URL=http://127.0.0.1:8000

echo "Starting the database..."
rm -rf "$PGDATA"
# <(...) hands initdb the password as a file that only exists for this one command.
"$PG_BIN/initdb" --pgdata="$PGDATA" --username="$POSTGRES_USER" --auth=scram-sha-256 \
    --pwfile=<(echo "$POSTGRES_PASSWORD") --encoding=UTF8 --locale=C.UTF-8 > /dev/null
"$PG_BIN/pg_ctl" --pgdata="$PGDATA" --log=/tmp/clinic-db.log --wait \
    --options="-c listen_addresses=127.0.0.1 -c port=5432 -c unix_socket_directories=/tmp" start
PGPASSWORD="$POSTGRES_PASSWORD" "$PG_BIN/createdb" --host=127.0.0.1 --username="$POSTGRES_USER" "$POSTGRES_DB"

# The same two steps as docker-compose.yml: build the tables, add the made-up sample data.
python -m clinic.manage migrate
python -m clinic.manage seed

# When the container is stopped: let the servers finish tidily, then stop the database.
# "immediate" skips saving the data to disk (measured: a few seconds, which pushed the whole
# stop past Docker's 10-second limit), and that's safe here: every start begins from scratch.
stop() {
    kill $(jobs -p) 2>/dev/null || true
    wait || true
    "$PG_BIN/pg_ctl" --pgdata="$PGDATA" --mode=immediate stop || true
    exit "${1:-0}"
}
trap stop TERM INT

python -m uvicorn clinic.api:app --host 127.0.0.1 --port 8000 &
python -m uvicorn voicebot.server:app --host 0.0.0.0 --port 7860 &

# If either server ever stops, stop the whole container (Docker or Hugging Face then restarts
# it), instead of leaving a half-working demo running.
wait -n || true
echo "A server stopped, so the container stops too."
stop 1
