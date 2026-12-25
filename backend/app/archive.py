"""The family's archive: list, open and delete stories."""

import json
import re
import shutil
from pathlib import Path

from app.conversation import audio_folder, end_call, read_call, turn_lock
from app.db import connect
from app.sarvam_client import SarvamClient

# A call lasts 10 minutes. After an hour, nobody is coming back to it.
ABANDONED_AFTER_MINUTES = 60


class StoryNotFound(Exception):
    """There is no story with this id."""


def list_stories(data_dir: Path) -> list[dict]:
    """Return every story, newest first, including those still being prepared."""
    with connect(data_dir) as db:
        rows = db.execute(
            "SELECT stories.id, stories.title, calls.status, calls.started_at,"
            " elders.name AS elder_name, elders.address_as"
            " FROM stories JOIN calls ON calls.id = stories.call_id"
            " JOIN elders ON elders.id = calls.elder_id ORDER BY stories.id DESC"
        )
        return [dict(row) for row in rows]


def read_story(data_dir: Path, story_id: int) -> dict:
    """Return one story, with each answer next to its translation."""
    story = _find(data_dir, story_id)
    call = read_call(data_dir, story["call_id"])
    translations = iter((story["translated_text"] or "").splitlines())
    answers = []
    question = None
    for turn in call["turns"]:
        if turn["speaker"] == "kathan":
            question = turn["text"]
            continue
        # Unclear answers have no text and no translation, but keep their audio.
        answers.append(
            {
                "turn_id": turn["id"],
                "question": question,
                "text": turn["text"],
                "translation": next(translations, None) if turn["text"] else None,
                "has_audio": turn["has_audio"],
            }
        )
        question = None
    names = ("title", "summary", "quote", "quote_translation")
    details = ("status", "elder_name", "address_as", "family_name", "language_code", "started_at")
    return {
        "id": story["id"],
        "call_id": story["call_id"],
        **{name: call[name] for name in details},
        **{name: story[name] for name in names},
        "answers": answers,
        "questions": _questions(data_dir, story_id),
    }


def ask_back(
    client: SarvamClient, data_dir: Path, story_id: int, asked_by: str, text: str
) -> dict:
    """Save a family member's question with a new call that it will open.

    The elder still hears the consent message first, and may say No.
    """
    call = read_call(data_dir, _find(data_dir, story_id)["call_id"])
    text = " ".join(text.split())
    # Text already in Hindi letters is asked exactly as the family wrote it.
    if re.search(r"[\u0904-\u0939]", text):
        question = text
    else:
        question = client.translate(text, "auto", call["language_code"], formal=True)
    said = " ".join(turn["text"] for turn in call["turns"])
    topics = [topic for topic in call["topics"] if topic not in said]
    with connect(data_dir) as db:
        # The story may have been deleted while the question was translated.
        if db.execute("SELECT 1 FROM stories WHERE id = ?", (story_id,)).fetchone() is None:
            raise StoryNotFound("This story does not exist")
        call_id = db.execute(
            "INSERT INTO calls (elder_id, family_name, topics, recipients) VALUES (?, ?, ?, ?)",
            (
                call["elder_id"],
                asked_by,
                json.dumps(topics, ensure_ascii=False),
                call["recipients"],
            ),
        ).lastrowid
        question_id = db.execute(
            "INSERT INTO family_questions"
            " (story_id, asked_by, text, translated_text, used_in_call_id)"
            " VALUES (?, ?, ?, ?, ?)",
            (story_id, asked_by, text, question, call_id),
        ).lastrowid
    return next(item for item in _questions(data_dir, story_id) if item["id"] == question_id)


def delete_story(data_dir: Path, story_id: int) -> None:
    """Delete a story with its call, every word and every recording."""
    call_id = _find(data_dir, story_id)["call_id"]
    # Wait for an answer that is still being saved, so that it is deleted too.
    with turn_lock(call_id):
        folder = audio_folder(data_dir, call_id)
        # Files go first. If that fails, the story is still listed to try again.
        if folder.exists():
            shutil.rmtree(folder)
        with connect(data_dir) as db:
            call = db.execute("SELECT elder_id FROM calls WHERE id = ?", (call_id,)).fetchone()
            if call is None:
                return
            # Calls that only wait to ask a question about this story go with it.
            waiting = [
                row["id"]
                for row in db.execute(
                    "SELECT calls.id FROM family_questions"
                    " JOIN calls ON calls.id = used_in_call_id"
                    " WHERE story_id = ? AND calls.status IN ('created', 'declined')",
                    (story_id,),
                )
            ]
            for old_call_id in (call_id, *waiting):
                db.execute("DELETE FROM calls WHERE id = ?", (old_call_id,))
            db.execute(
                "DELETE FROM elders WHERE id = ?"
                " AND NOT EXISTS (SELECT 1 FROM calls WHERE elder_id = elders.id)",
                (call["elder_id"],),
            )
    for old_call_id in waiting:
        # Only Kathan's spoken consent message can be here.
        shutil.rmtree(audio_folder(data_dir, old_call_id), ignore_errors=True)
    with connect(data_dir) as db:
        # Clear the text from SQLite's side file as well.
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def end_abandoned_calls(data_dir: Path) -> list[int]:
    """End calls whose page was closed without Stop, and return their ids."""
    with connect(data_dir) as db:
        rows = db.execute(
            "SELECT id FROM calls WHERE status = 'active'"
            " AND started_at < strftime('%Y-%m-%dT%H:%M:%SZ', 'now', ?)",
            (f"-{ABANDONED_AFTER_MINUTES} minutes",),
        ).fetchall()
    for row in rows:
        end_call(data_dir, row["id"])
    return [row["id"] for row in rows]


def _questions(data_dir: Path, story_id: int) -> list[dict]:
    """The family's questions about a story, and what became of each one."""
    with connect(data_dir) as db:
        rows = db.execute(
            "SELECT family_questions.id, asked_by, text, family_questions.translated_text,"
            " used_in_call_id AS call_id, calls.status AS call_status,"
            " answers.id AS answer_story_id"
            " FROM family_questions JOIN calls ON calls.id = used_in_call_id"
            " LEFT JOIN stories AS answers ON answers.call_id = calls.id"
            " WHERE family_questions.story_id = ? ORDER BY family_questions.id",
            (story_id,),
        )
        return [dict(row) for row in rows]


def _find(data_dir: Path, story_id: int) -> dict:
    with connect(data_dir) as db:
        story = db.execute("SELECT * FROM stories WHERE id = ?", (story_id,)).fetchone()
    if story is None:
        raise StoryNotFound("This story does not exist")
    return dict(story)
