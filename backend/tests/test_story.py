"""Tests for building a story in saved steps, with made-up words and no Redis."""

import json
import re
import unicodedata
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import story, worker
from app.config import Settings
from app.db import connect, create_tables
from app.prompts.story_writer import STORY_PROMPT
from app.sarvam_client import SarvamError
from app.story import (
    StoryError,
    build_story,
    find_quote,
    mark_failed,
    split_text,
    unfinished_calls,
)


@pytest.fixture
def data_dir(tmp_path):
    create_tables(tmp_path)
    return tmp_path


def written(title="A title", summary="A summary.", quote="पहला जवाब", **changes):
    reply = {"title": title, "summary": summary, "quote": quote, **changes}
    return json.dumps(reply, ensure_ascii=False)


class FakeSarvam:
    """Translates by wrapping the text. Fails once `fail_after` calls are done."""

    translate_limit = 40

    def __init__(self):
        self.translated = []
        self.fail_after = None
        self.replies = []
        self.asked = []

    def write_story(self, messages):
        self.asked.append(messages)
        return self.replies.pop(0) if self.replies else written()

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
    assert sarvam.asked == []
    saved = read_story(data_dir, call_id)
    assert saved["translated_text"] == ""
    assert saved["title"] is None
    assert saved["quote_translation"] is None
    assert read_status(data_dir, call_id) == "ready"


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


def test_title_summary_and_real_quote_are_saved(sarvam, data_dir):
    call_id = add_call(data_dir)
    sarvam.replies = ["```json\n" + written(quote=" दूसरा  जवाब ") + "\n```"]
    build_story(sarvam, data_dir, call_id)
    saved = read_story(data_dir, call_id)
    assert saved["title"] == "A title"
    assert saved["summary"] == "A summary."
    assert saved["quote"] == "दूसरा जवाब"
    assert saved["quote_translation"] == "<दूसरा जवाब>"
    assert len(sarvam.asked) == 1
    prompt = sarvam.asked[0][0]["content"]
    assert "The elder is नमूना. The family calls them दादी." in prompt
    assert "<transcript>\nपहला जवाब\nदूसरा जवाब\n</transcript>" in prompt
    assert "<translation>\n<पहला जवाब>\n<दूसरा जवाब>\n</translation>" in prompt


def test_familys_words_cannot_fill_in_the_prompt(sarvam, data_dir):
    call_id = add_call(data_dir, answers=("{translated_text} {title}",))
    sarvam.replies = [written(quote="")]
    build_story(sarvam, data_dir, call_id)
    assert "<transcript>\n{translated_text} {title}\n</transcript>" in str(
        sarvam.asked[0][0]["content"]
    )


def test_invented_quote_gets_one_more_chance(sarvam, data_dir):
    call_id = add_call(data_dir)
    sarvam.replies = [written(quote="मैंने यह कभी नहीं कहा"), written(title="Second")]
    build_story(sarvam, data_dir, call_id)
    saved = read_story(data_dir, call_id)
    assert (saved["title"], saved["quote"]) == ("Second", "पहला जवाब")
    assert [message["role"] for message in sarvam.asked[1]] == ["user", "assistant", "user"]
    assert "not in the original transcript" in sarvam.asked[1][2]["content"]


@pytest.mark.parametrize("second", [written(quote="झूठ"), "not json"])
def test_invented_quote_is_never_shown(sarvam, data_dir, second):
    call_id = add_call(data_dir)
    sarvam.replies = [written(quote="झूठ"), second]
    build_story(sarvam, data_dir, call_id)
    saved = read_story(data_dir, call_id)
    assert saved["title"] == "A title"
    assert saved["quote"] is None
    assert saved["quote_translation"] is None
    assert len(sarvam.asked) == 2
    assert read_status(data_dir, call_id) == "ready"


def test_story_may_have_no_quote(sarvam, data_dir):
    call_id = add_call(data_dir)
    sarvam.replies = [written(quote="")]
    build_story(sarvam, data_dir, call_id)
    assert read_story(data_dir, call_id)["quote"] is None
    assert len(sarvam.asked) == 1


@pytest.mark.parametrize(
    "bad",
    ["", "sorry", "{", "[1]", "{}", written(title=" "), written(summary=None), written(quote=5)],
)
def test_bad_reply_is_tried_again(sarvam, data_dir, bad):
    call_id = add_call(data_dir)
    sarvam.replies = [bad, written()]
    build_story(sarvam, data_dir, call_id)
    assert read_story(data_dir, call_id)["title"] == "A title"

    other = add_call(data_dir)
    sarvam.replies = [bad, bad]
    with pytest.raises(StoryError):
        build_story(sarvam, data_dir, other)
    assert read_story(data_dir, other)["last_step"] == "translate"
    assert read_status(data_dir, other) == "processing"


SPOKEN = "मुझे आम बहुत पसंद था।\nमेरी नानी, रोज़  शाम को आती थीं।"


@pytest.mark.parametrize(
    ("quote", "found"),
    [
        ("मुझे आम बहुत पसंद था।", "मुझे आम बहुत पसंद था।"),
        ("आम बहुत पसंद था", "आम बहुत पसंद था"),
        ("“मेरी नानी, रोज़ शाम को आती थीं।”", "मेरी नानी, रोज़ शाम को आती थीं।"),
        ("मेरी  नानी", "मेरी नानी"),
        ("", None),
        ("।", None),
        ("मुझे सेब बहुत पसंद था।", None),
        ("मुझे आम बहुत पसंद थ", None),  # Cut in the middle of a word.
        ("झे आम", None),
        ("पसंद था। मेरी नानी", None),  # Joins two different answers.
    ],
)
def test_find_quote(quote, found):
    assert find_quote(quote, SPOKEN) == found


def test_find_quote_accepts_both_ways_of_storing_a_letter():
    single, double = "पे\u095c", "पे\u0921\u093c"
    assert single != double
    assert find_quote(double, single) == find_quote(single, double)
    assert find_quote(double, single) == unicodedata.normalize("NFC", double)


def test_prompt_matches_the_design():
    text = (Path(__file__).parents[2] / "prompt.md").read_text(encoding="utf-8")
    section = text.split("## B4.")[1]
    assert re.search(r"```text\n(.*?)```", section, re.DOTALL)[1] == STORY_PROMPT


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
