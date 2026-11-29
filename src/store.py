"""Storage for Pixi.

If the DATABASE_URL environment variable is set (on Render), data lives in
PostgreSQL. Otherwise it lives in a local SQLite file (data/progress.db), so
you can still run and test everything on your laptop.

Everything the bot needs to remember is in a few small tables:
  progress  - NeetCode problems you marked done/skipped
  meta      - small settings (start date, GitHub token expiry, ...)
  checkins  - your answers to "what's blocking you?"
  kv        - JSON blobs: the project list ("registry") and project cards
  email_items - to-dos found in your email (sender, subject, short snippet, deadline)
  email_seen  - ids of emails already looked at (ids only, no content)
"""
import os
import sqlite3
import time
from pathlib import Path

SQLITE_PATH = Path(__file__).resolve().parent.parent / "data" / "progress.db"

SCHEMA = (
    "CREATE TABLE IF NOT EXISTS progress (slug TEXT PRIMARY KEY, status TEXT, updated TEXT)",
    "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)",
    "CREATE TABLE IF NOT EXISTS checkins (day TEXT, reason TEXT)",
    "CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT)",
    "CREATE TABLE IF NOT EXISTS email_items (gmail_id TEXT PRIMARY KEY, sender TEXT, "
    "sender_addr TEXT, subject TEXT, received TEXT, snippet TEXT, kind TEXT, priority TEXT, "
    "deadline TEXT, why TEXT, status TEXT, created TEXT)",
    "CREATE TABLE IF NOT EXISTS email_seen (gmail_id TEXT PRIMARY KEY, seen TEXT)",
)
_ready = set()  # which databases already have their tables (checked once per run)


class Conn:
    """Same calls for both databases. Write SQL with ? placeholders."""

    def __init__(self, raw, postgres):
        self.raw = raw
        self.postgres = postgres

    def execute(self, sql, params=()):
        if self.postgres:
            sql = sql.replace("?", "%s")
        return self.raw.execute(sql, params)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is None:
                self.raw.commit()
            else:
                self.raw.rollback()
        finally:
            self.raw.close()


def using_postgres() -> bool:
    return bool(os.environ.get("DATABASE_URL"))


def _open():
    url = os.environ.get("DATABASE_URL")
    if url:
        import psycopg  # only needed on Render

        last = None
        for attempt in range(3):  # a brief network blip shouldn't crash a handler
            try:
                return Conn(psycopg.connect(url, connect_timeout=10, prepare_threshold=None), True), url
            except psycopg.OperationalError as e:
                last = e
                time.sleep(1 + attempt)
        raise last
    SQLITE_PATH.parent.mkdir(parents=True, exist_ok=True)
    return Conn(sqlite3.connect(SQLITE_PATH), False), str(SQLITE_PATH)


def connect() -> Conn:
    conn, ident = _open()
    if ident not in _ready:
        try:
            for statement in SCHEMA:
                conn.execute(statement)
            conn.raw.commit()
        except Exception:
            conn.raw.close()
            raise
        _ready.add(ident)
    return conn


# ---- small helpers -------------------------------------------------------
UPSERT_KV = (
    "INSERT INTO kv (key, value) VALUES (?, ?) "
    "ON CONFLICT (key) DO UPDATE SET value = excluded.value"
)


def kv_get(key):
    with connect() as c:
        row = c.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def kv_set(key, value):
    with connect() as c:
        c.execute(UPSERT_KV, (key, value))