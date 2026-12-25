"""The SQLite database: one file inside the data folder."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

DATABASE_NAME = "kathan.db"
BUSY_TIMEOUT_SECONDS = 10

# Times are UTC text, such as 2026-12-26T09:30:00Z. Deleted ids are never used
# again, so an old link cannot open someone else's story.
TABLES = """
CREATE TABLE IF NOT EXISTS elders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    address_as TEXT NOT NULL,
    language_code TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;

CREATE TABLE IF NOT EXISTS calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    elder_id INTEGER NOT NULL REFERENCES elders (id) ON DELETE CASCADE,
    family_name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'created' CHECK (
        status IN ('created', 'declined', 'active', 'processing', 'ready', 'failed')
    ),
    topics TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(topics)),
    recipients TEXT NOT NULL,
    consented_at TEXT,
    started_at TEXT,
    ended_at TEXT,
    -- A call can never start without a recorded Yes.
    CHECK (status IN ('created', 'declined') OR consented_at IS NOT NULL)
) STRICT;

CREATE INDEX IF NOT EXISTS calls_by_elder ON calls (elder_id);

CREATE TABLE IF NOT EXISTS turns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    call_id INTEGER NOT NULL REFERENCES calls (id) ON DELETE CASCADE,
    position INTEGER NOT NULL CHECK (position >= 0),
    speaker TEXT NOT NULL CHECK (speaker IN ('elder', 'kathan')),
    text TEXT NOT NULL,
    audio_path TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    -- Sending the same turn twice cannot save it twice.
    UNIQUE (call_id, position)
) STRICT;

-- One story for each call. last_step is the last finished step of the job.
CREATE TABLE IF NOT EXISTS stories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    call_id INTEGER NOT NULL UNIQUE REFERENCES calls (id) ON DELETE CASCADE,
    title TEXT,
    summary TEXT,
    quote TEXT,
    quote_translation TEXT,
    original_text TEXT,
    translated_text TEXT,
    target_language TEXT,
    last_step TEXT
) STRICT;

-- A question from the family opens one call. Deleting the story or that call
-- deletes the question too.
CREATE TABLE IF NOT EXISTS family_questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    story_id INTEGER NOT NULL REFERENCES stories (id) ON DELETE CASCADE,
    asked_by TEXT NOT NULL,
    text TEXT NOT NULL,
    translated_text TEXT NOT NULL,
    used_in_call_id INTEGER NOT NULL UNIQUE REFERENCES calls (id) ON DELETE CASCADE
) STRICT;

CREATE INDEX IF NOT EXISTS family_questions_by_story ON family_questions (story_id);

-- Costs are kept when a call is deleted, because the credits are still spent.
CREATE TABLE IF NOT EXISTS api_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    call_id INTEGER REFERENCES calls (id) ON DELETE SET NULL,
    product TEXT NOT NULL,
    units INTEGER NOT NULL,
    estimated_cost REAL NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;

CREATE INDEX IF NOT EXISTS api_usage_by_call ON api_usage (call_id);
"""


def create_tables(data_dir: Path) -> None:
    """Create any missing tables. Safe to run at every start."""
    data_dir.mkdir(parents=True, exist_ok=True)
    with connect(data_dir) as db:
        # Lets the app keep reading while the background worker writes.
        db.execute("PRAGMA journal_mode = WAL")
        db.executescript(TABLES)
        # This column was added later, so databases made before it need it too.
        columns = {row["name"] for row in db.execute("PRAGMA table_info(stories)")}
        if "quote_translation" not in columns:
            db.execute("ALTER TABLE stories ADD COLUMN quote_translation TEXT")


@contextmanager
def connect(data_dir: Path) -> Iterator[sqlite3.Connection]:
    """Open the database for one piece of work.

    Everything is saved together at the end, or not at all if an error happens.
    """
    db = sqlite3.connect(data_dir / DATABASE_NAME, timeout=BUSY_TIMEOUT_SECONDS)
    try:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        # Overwrite deleted stories instead of leaving them in the file.
        db.execute("PRAGMA secure_delete = ON")
        with db:
            yield db
    finally:
        db.close()
