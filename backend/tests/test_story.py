"""Tests for building a story in saved steps, with made-up words and no Redis."""

from types import SimpleNamespace

import pytest

from app import story, worker
from app.config import Settings
from app.db import connect, create_tables
from app.sarvam_client import SarvamError
from app.story import build_story, mark_failed, split_text, unfinished_calls


@pytest.fixture
def data_dir(tmp_path):
    create_tables(tmp_path)
    return tmp_path


class FakeSarvam:
    """Translates by wrapping the text. Fails once `fail_after` calls are done."""

    translate_limit = 40

    def __init__(self):
        self.translated = []
        self.fail_after = None

    def translate(self, text, source, target):
        assert len(text) <= self.translate_limit
        if self.fail_after is not None and len(self.translated) >= self.fail_after:
            raise SarvamError("failed")
        self.translated.append((text, source, target))
        return f"<{text}>"


@pytest.fixture
def sarvam():
    return FakeSarvam()


def add_call(data_dir, status="processing", answers=("पहला जवाब", "", "दूसरा जवाब")):
    """Add a call where Kathan speaks before each answer."""
    with connect(data_dir) as db:
        elder_id = db.execute(
            "INSERT INTO elders (name, address_as, language_code) VALUES ('नमूना', 'दादी', 'hi-IN')"
        ).lastrowid
        call_id = db.execute(
            "INSERT INTO calls (elder_id, family_name, recipients, status, consented_at)"
            " VALUES (?, 'Sample', 'Family', ?, '2026-12-26T09:30:00Z')",
            (elder_id, status),
        ).lastrowid
        for number, answer in enumerate(answers):
            for offset, speaker, text in ((0, "kathan", "सवाल?"), (1, "elder", answer)):
                db.execute(
                    "INSERT INTO turns (call_id, position, speaker, text) VALUES (?, ?, ?, ?)",
                    (call_id, number * 2 + offset, speaker, text),
                )
        return call_id


def read_story(data_dir, call_id):
    with connect(data_dir) as db:
        row = db.execute("SELECT * FROM stories WHERE call_id = ?", (call_id,)).fetchone()
    return dict(row) if row else None


def read_status(data_dir, call_id):
    with connect(data_dir) as db:
        return db.execute("SELECT status FROM calls WHERE id = ?", (call_id,)).fetchone()[0]


@pytest.fixture
def steps(monkeypatch):
    """Three made-up steps. Put a name in `broken` to make that step fail."""
    record = SimpleNamespace(ran=[], broken=set(), seen={})

    def make(name, column):
        def step(client, call, so_far):
            record.ran.append(name)
            record.seen[name] = dict(so_far)
            if name in record.broken:
                raise RuntimeError("failed")
            return {column: f"{name} result"}

        return step

    monkeypatch.setattr(
        story,
        "STEPS",
        {
            "one": make("one", "original_text"),
            "two": make("two", "translated_text"),
            "three": make("three", "title"),
        },
    )
    return record


def test_story_has_only_the_elders_words_in_order(sarvam, data_dir):
    call_id = add_call(data_dir)
    build_story(sarvam, data_dir, call_id)
    assert read_story(data_dir, call_id)["original_text"] == "पहला जवाब\nदूसरा जवाब"
    assert read_status(data_dir, call_id) == "ready"


def test_call_without_answers_still_finishes(sarvam, data_dir):
    call_id = add_call(data_dir, answers=())
    build_story(sarvam, data_dir, call_id)
    assert read_story(data_dir, call_id)["original_text"] == ""
    assert read_status(data_dir, call_id) == "ready"


def test_each_answer_is_translated_on_its_own_line(sarvam, data_dir):
    long_answer = "हम गाँव में रहते थे। वहाँ एक नदी थी। हम रोज़ नहाते थे।"
    call_id = add_call(data_dir, answers=("पहला\nजवाब", long_answer, "", "आखिरी"))
    build_story(sarvam, data_dir, call_id)
    saved = read_story(data_dir, call_id)
    assert saved["original_text"].splitlines() == ["पहला जवाब", long_answer, "आखिरी"]
    assert saved["translated_text"].splitlines() == [
        "<पहला जवाब>",
        "<हम गाँव में रहते थे। वहाँ एक नदी थी।> <हम रोज़ नहाते थे।>",
        "<आखिरी>",
    ]
    assert saved["target_language"] == "en-IN"
    assert {(source, target) for _, source, target in sarvam.translated} == {("hi-IN", "en-IN")}


def test_failed_translation_is_retried_without_losing_the_original(sarvam, data_dir):
    call_id = add_call(data_dir)
    sarvam.fail_after = 1
    with pytest.raises(SarvamError):
        build_story(sarvam, data_dir, call_id)
    saved = read_story(data_dir, call_id)
    assert saved["last_step"] == "assemble"
    assert saved["original_text"] == "पहला जवाब\nदूसरा जवाब"
    assert saved["translated_text"] is None
    sarvam.fail_after = None
    build_story(sarvam, data_dir, call_id)
    assert read_story(data_dir, call_id)["translated_text"] == "<पहला जवाब>\n<दूसरा जवाब>"


def test_nothing_is_translated_when_nothing_was_said(sarvam, data_dir):
    call_id = add_call(data_dir, answers=("", ""))
    build_story(sarvam, data_dir, call_id)
    assert sarvam.translated == []
    assert read_story(data_dir, call_id)["translated_text"] == ""


@pytest.mark.parametrize(
    ("text", "limit", "pieces"),
    [
        ("", 10, []),
        ("एक। दो? तीन!", 50, ["एक। दो? तीन!"]),
        ("aaa. bbb. ccc.", 9, ["aaa. bbb.", "ccc."]),
        ("aaa. bbb. ccc.", 8, ["aaa.", "bbb.", "ccc."]),
        ("aa bb cc dd", 5, ["aa bb", "cc dd"]),
        ("aaaaaaa", 3, ["aaa", "aaa", "a"]),
        ("a. bbbbbb cc. d.", 6, ["a.", "bbbbbb", "cc. d."]),
    ],
)
def test_split_text(text, limit, pieces):
    assert split_text(text, limit) == pieces


@pytest.mark.parametrize("limit", [1, 7, 40, 1000])
def test_split_text_never_loses_words_or_passes_the_limit(limit):
    text = "हम गाँव में रहते थे। वहाँ एक नदी थी! क्या आप जानते हैं? " * 30
    pieces = split_text(text, limit)
    assert all(0 < len(piece) <= limit for piece in pieces)
    assert "".join("".join(pieces).split()) == "".join(text.split())


def test_failure_keeps_finished_steps_and_continues_from_there(sarvam, data_dir, steps):
    call_id = add_call(data_dir)
    steps.broken = {"two"}
    with pytest.raises(RuntimeError):
        build_story(sarvam, data_dir, call_id)
    saved = read_story(data_dir, call_id)
    assert saved["last_step"] == "one"
    assert saved["original_text"] == "one result"
    assert read_status(data_dir, call_id) == "processing"

    steps.broken = set()
    build_story(sarvam, data_dir, call_id)
    # The finished step is not repeated, so it is not paid for again.
    assert steps.ran == ["one", "two", "two", "three"]
    assert steps.seen["three"]["translated_text"] == "two result"
    saved = read_story(data_dir, call_id)
    assert saved["title"] == "three result"
    assert saved["last_step"] == "three"
    assert read_status(data_dir, call_id) == "ready"


def test_building_twice_does_nothing_more(sarvam, data_dir, steps):
    call_id = add_call(data_dir)
    build_story(sarvam, data_dir, call_id)
    build_story(sarvam, data_dir, call_id)
    assert steps.ran == ["one", "two", "three"]


@pytest.mark.parametrize("status", ["created", "declined", "active", "ready", "failed"])
def test_only_ended_calls_are_built(sarvam, data_dir, steps, status):
    call_id = add_call(data_dir, status)
    build_story(sarvam, data_dir, call_id)
    assert steps.ran == []
    assert read_story(data_dir, call_id) is None
    assert read_status(data_dir, call_id) == status


def test_call_deleted_before_or_during_the_job(sarvam, data_dir, monkeypatch):
    build_story(sarvam, data_dir, 999)
    call_id = add_call(data_dir)

    def delete(client, call, so_far):
        with connect(data_dir) as db:
            db.execute("DELETE FROM elders")
        return {"original_text": "must not come back"}

    monkeypatch.setattr(story, "STEPS", {"delete": delete, "never": None})
    build_story(sarvam, data_dir, call_id)
    assert read_story(data_dir, call_id) is None


def test_slower_of_two_workers_stops_without_overwriting(sarvam, data_dir, steps, monkeypatch):
    call_id = add_call(data_dir)
    first_step = story.STEPS["one"]

    def slow(client, call, so_far):
        monkeypatch.setitem(story.STEPS, "one", first_step)
        build_story(sarvam, data_dir, call_id)  # Another worker finishes everything meanwhile.
        return {"original_text": "late result"}

    monkeypatch.setitem(story.STEPS, "one", slow)
    build_story(sarvam, data_dir, call_id)
    assert steps.ran == ["one", "two", "three"]
    assert read_story(data_dir, call_id)["original_text"] == "one result"


def test_mark_failed_only_changes_a_call_in_progress(data_dir):
    building, ready = add_call(data_dir), add_call(data_dir, "ready")
    mark_failed(data_dir, building)
    mark_failed(data_dir, ready)
    assert read_status(data_dir, building) == "failed"
    assert read_status(data_dir, ready) == "ready"


def test_unfinished_calls_are_found(data_dir):
    first = add_call(data_dir)
    for status in ("active", "ready", "failed", "declined"):
        add_call(data_dir, status)
    last = add_call(data_dir)
    assert unfinished_calls(data_dir) == [first, last]


@pytest.mark.parametrize(
    ("should_retry", "status"), [(True, "processing"), (False, "failed")], ids=["retry", "last"]
)
def test_job_fails_only_after_the_last_retry(data_dir, steps, monkeypatch, should_retry, status):
    call_id = add_call(data_dir)
    steps.broken = {"one"}
    monkeypatch.setattr(worker, "load_settings", lambda: Settings(data_dir=data_dir))
    monkeypatch.setattr(
        worker, "get_current_job", lambda: SimpleNamespace(should_retry=should_retry)
    )
    # The error is passed on, because RQ needs it to retry.
    with pytest.raises(RuntimeError):
        worker.run_story(call_id)
    assert read_status(data_dir, call_id) == status
