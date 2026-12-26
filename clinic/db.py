"""
Connecting to the clinic database and running migrations.

We use psycopg (version 3), the standard way for Python to talk to Postgres,
and write plain SQL so you can see exactly what the database is asked to do.
"""

import os
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = PROJECT_ROOT / "db" / "migrations"


def database_url(dbname: str | None = None) -> str:
    """The database's address, built from the POSTGRES_* lines in .env."""
    load_dotenv(PROJECT_ROOT / ".env")
    user = os.environ["POSTGRES_USER"]
    password = os.environ["POSTGRES_PASSWORD"]
    # On the laptop the database is at 127.0.0.1:5433. Inside Docker (Stage 9) it's the
    # container called "db" on the normal port 5432; docker-compose.yml sets these two.
    host = os.getenv("POSTGRES_HOST", "127.0.0.1")
    port = os.getenv("POSTGRES_PORT", "5433")
    name = dbname or os.environ["POSTGRES_DB"]
    return f"postgresql://{user}:{password}@{host}:{port}/{name}"


def connect(dbname: str | None = None) -> psycopg.Connection:
    """
    Open a connection. Changes are only saved when you commit:
        with connect() as conn:   # commits at the end of the block if all went well,
            ...                   # or rolls everything back if there was an error
    """
    return psycopg.connect(database_url(dbname))


def migrate(conn: psycopg.Connection) -> list[str]:
    """
    Run every migration file that hasn't run yet, in number order.
    A table called schema_migrations remembers which ones have run.
    Returns the names of the files it ran.
    """
    conn.execute("""
        CREATE TABLE IF NOT EXISTS schema_migrations (
            filename    TEXT PRIMARY KEY,
            applied_at  TIMESTAMPTZ NOT NULL DEFAULT now()
        )""")
    done = {row[0] for row in conn.execute("SELECT filename FROM schema_migrations")}
    ran = []
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        if path.name in done:
            continue
        # Each file runs inside a transaction: all of it happens, or none of it.
        with conn.transaction():
            conn.execute(path.read_text(encoding="utf-8"))
            conn.execute("INSERT INTO schema_migrations (filename) VALUES (%s)", (path.name,))
        ran.append(path.name)
    return ran


def recreate_database(name: str) -> None:
    """
    Delete and re-create a throwaway database (for tests and evaluations), with
    all migrations applied. Refuses to touch the real clinic database.
    """
    load_dotenv(PROJECT_ROOT / ".env")
    if name == os.environ["POSTGRES_DB"]:
        raise ValueError(f"Refusing to delete the real database ({name}).")
    with psycopg.connect(database_url("postgres"), autocommit=True, connect_timeout=3) as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        admin.execute(f'CREATE DATABASE "{name}"')
    with connect(name) as conn:
        conn.autocommit = True
        migrate(conn)


def clinic_timezone(conn: psycopg.Connection) -> ZoneInfo:
    """The clinic's time zone, read from the database (one source of truth)."""
    name = conn.execute("SELECT clinic_timezone()").fetchone()[0]
    return ZoneInfo(name)
