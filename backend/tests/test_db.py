"""Tests for the database rules, in a temporary folder with made-up people."""

import re
import sqlite3
import threading

import pytest

from app.db import connect, create_tables


@pytest.fixture
def data_dir(tmp_path):
    folder = tmp_path / "data"
    create_tables(folder)
    return folder


@pytest.fixture
def call_id(data_dir):
    """One elder with one new call."""
    with connect(data_dir) as db:
        elder_id = db.execute(
            "INSERT INTO elders (name, address_as, language_code) VALUES ('नमूना', 'दादी', 'hi-IN')"
        ).lastrowid
        return db.execute(
            "INSERT INTO calls (elder_id, family_name, recipients) VALUES (?, 'Sample', 'Family')",
            (elder_id,),
        ).lastrowid


def add_turn(data_dir, call_id, position, text="made-up answer", speaker="elder"):
    with connect(data_dir) as db:
        db.execute(
            "INSERT INTO turns (call_id, position, speaker, text) VALUES (?, ?, ?, ?)",
            (call_id, position, speaker, text),
        )


def count(data_dir, table):
    with connect(data_dir) as db:
        return db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def test_older_database_gets_the_new_column_and_keeps_its_data(data_dir, call_id):
    with connect(data_dir) as db:
        db.execute("ALTER TABLE stories DROP COLUMN quote_translation")
        db.execute("INSERT INTO stories (call_id, title) VALUES (?, 'Kept')", (call_id,))
    create_tables(data_dir)
    create_tables(data_dir)
    with connect(data_dir) as db:
        story = db.execute("SELECT * FROM stories").fetchone()
    assert story["title"] == "Kept"
    assert story["quote_translation"] is None


def test_new_call_has_safe_defaults(data_dir, call_id):
    with connect(data_dir) as db:
        call = db.execute("SELECT * FROM calls WHERE id = ?", (call_id,)).fetchone()
        elder = db.execute("SELECT * FROM elders").fetchone()
    assert call["status"] == "created"
    assert call["topics"] == "[]"
    assert call["consented_at"] is None
    assert elder["address_as"] == "दादी"
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", elder["created_at"])


def test_creating_tables_again_keeps_the_data(data_dir, call_id):
    create_tables(data_dir)
    assert count(data_dir, "calls") == 1


@pytest.mark.parametrize("status", ["active", "processing", "ready", "failed"])
def test_call_cannot_start_without_consent(data_dir, call_id, status):
    with pytest.raises(sqlite3.IntegrityError), connect(data_dir) as db:
        db.execute("UPDATE calls SET status = ?", (status,))
    with connect(data_dir) as db:
        db.execute(
            "UPDATE calls SET status = ?, consented_at = '2026-12-26T09:30:00Z'", (status,)
        )
        assert db.execute("SELECT status FROM calls").fetchone()["status"] == status


def test_call_can_be_declined_without_consent(data_dir, call_id):
    with connect(data_dir) as db:
        db.execute("UPDATE calls SET status = 'declined'")


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE calls SET status = 'unknown'",
        "UPDATE calls SET topics = 'not json'",
        "UPDATE calls SET elder_id = 999",
        "UPDATE calls SET family_name = NULL",
    ],
)
def test_invalid_call_values_are_refused(data_dir, call_id, statement):
    with pytest.raises(sqlite3.IntegrityError), connect(data_dir) as db:
        db.execute(statement)


def test_same_turn_cannot_be_saved_twice(data_dir, call_id):
    add_turn(data_dir, call_id, 0)
    with pytest.raises(sqlite3.IntegrityError):
        add_turn(data_dir, call_id, 0, text="sent again")
    assert count(data_dir, "turns") == 1


def test_unknown_speaker_is_refused(data_dir, call_id):
    with pytest.raises(sqlite3.IntegrityError):
        add_turn(data_dir, call_id, 0, speaker="someone")


def test_error_undoes_the_whole_piece_of_work(data_dir, call_id):
    with pytest.raises(RuntimeError), connect(data_dir) as db:
        db.execute("DELETE FROM calls")
        raise RuntimeError
    assert count(data_dir, "calls") == 1


def test_deleting_an_elder_removes_their_words_but_keeps_costs(data_dir, call_id):
    marker = "PRIVATE-MARKER"
    add_turn(data_dir, call_id, 0, text=marker)
    with connect(data_dir) as db:
        db.execute(
            "INSERT INTO api_usage (call_id, product, units, estimated_cost)"
            " VALUES (?, 'stt', 3, 0.1)",
            (call_id,),
        )
    assert any(marker.encode() in file.read_bytes() for file in data_dir.iterdir())

    with connect(data_dir) as db:
        db.execute("DELETE FROM elders")
    assert count(data_dir, "calls") == 0
    assert count(data_dir, "turns") == 0
    assert not any(marker.encode() in file.read_bytes() for file in data_dir.iterdir())
    with connect(data_dir) as db:
        usage = db.execute("SELECT * FROM api_usage").fetchone()
    assert usage["call_id"] is None
    assert usage["estimated_cost"] == 0.1


def test_deleted_ids_are_not_used_again(data_dir, call_id):
    with connect(data_dir) as db:
        elder_id = db.execute("SELECT elder_id FROM calls").fetchone()["elder_id"]
        db.execute("DELETE FROM calls")
        new_id = db.execute(
            "INSERT INTO calls (elder_id, family_name, recipients) VALUES (?, 'Sample', 'Family')",
            (elder_id,),
        ).lastrowid
    assert new_id > call_id


def test_turns_can_be_saved_at_the_same_time(data_dir, call_id):
    threads = [
        threading.Thread(target=add_turn, args=(data_dir, call_id, position))
        for position in range(20)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert count(data_dir, "turns") == 20
