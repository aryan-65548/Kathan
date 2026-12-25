"""Tests for a family's question opening the elder's next call, with made-up people."""

import pytest
from test_archive import everything_on_disk, story_id  # noqa: F401
from test_call_turns import (  # noqa: F401
    FAILED,
    call_id,
    client,
    consent,
    end,
    read,
    sarvam,
    send,
    texts,
)

from app.db import connect

QUESTION = {"asked_by": " रिया ", "text": "What was  your school like?"}
TRANSLATED = "आपका विद्यालय कैसा था?"


@pytest.fixture(autouse=True)
def translations(sarvam, story_id):  # noqa: F811
    """After the story is built, record what is translated for the questions."""
    asked = []

    def translate(text, source, target, formal=False):
        if "translate" in sarvam.errors:
            raise sarvam.errors["translate"]
        asked.append((text, source, target, formal))
        return TRANSLATED

    sarvam.translate = translate
    return asked


def ask(client, story_id, **changes):  # noqa: F811
    return client.post(f"/api/stories/{story_id}/questions", json={**QUESTION, **changes})


def questions(client, story_id):  # noqa: F811
    return client.get(f"/api/stories/{story_id}").json()["questions"]


def test_question_is_translated_and_waits_in_a_new_call(
    client,  # noqa: F811
    call_id,  # noqa: F811
    story_id,  # noqa: F811
    translations,
):
    assert questions(client, story_id) == []
    response = ask(client, story_id)
    assert response.status_code == 201
    question = response.json()
    assert questions(client, story_id) == [question]
    assert (question["asked_by"], question["text"]) == ("रिया", "What was your school like?")
    assert question["translated_text"] == TRANSLATED
    assert question["call_status"] == "created"
    assert question["answer_story_id"] is None
    assert translations == [("What was your school like?", "auto", "hi-IN", True)]

    first, second = read(client, call_id), read(client, question["call_id"])
    assert second["id"] != first["id"]
    assert second["elder_id"] == first["elder_id"]
    assert second["recipients"] == first["recipients"]
    assert second["family_name"] == "रिया"
    # Nothing is asked, and nothing recorded, before the elder agrees again.
    assert second["consented_at"] is None
    assert second["turns"] == []


def test_elder_hears_the_question_and_who_asked(client, sarvam, story_id):  # noqa: F811
    question = ask(client, story_id).json()
    message = client.get(f"/api/calls/{question['call_id']}/consent").json()["message"]
    assert "रिया की इच्छा है" in message
    asked_before = len(sarvam.asked)
    call = consent(client, question["call_id"]).json()
    opening = f"नमस्ते दादी जी। रिया ने आपके लिए एक सवाल भेजा है। {TRANSLATED}"
    assert texts(call) == [opening]
    assert call["turns"][0]["has_audio"]
    assert sarvam.spoken[-1] == opening
    # The words are fixed, so the AI cannot change or forget the question.
    assert len(sarvam.asked) == asked_before

    send(client, question["call_id"], 1)
    prompt = sarvam.asked[-1][0]["content"]
    assert f"if any: {TRANSLATED} (from रिया, already asked)" in prompt


def test_question_is_asked_even_when_sarvam_is_down(client, sarvam, story_id):  # noqa: F811
    question = ask(client, story_id).json()
    sarvam.errors = {"question": FAILED, "speak": FAILED}
    call = consent(client, question["call_id"]).json()
    assert TRANSLATED in texts(call)[0]


@pytest.mark.parametrize("text", ["आपका स्कूल कैसा था?", "आपका school कैसा था?"])
def test_hindi_question_is_asked_as_written(client, story_id, translations, text):  # noqa: F811
    question = ask(client, story_id, text=text).json()
    assert question["translated_text"] == text
    assert translations == []


def test_failed_translation_saves_nothing(client, sarvam, story_id):  # noqa: F811
    sarvam.errors = {"translate": FAILED}
    assert ask(client, story_id).status_code == 502
    assert questions(client, story_id) == []
    sarvam.errors = {}
    assert ask(client, story_id).status_code == 201


def test_each_question_opens_its_own_call(client, story_id):  # noqa: F811
    first, second = ask(client, story_id).json(), ask(client, story_id, asked_by="अमन").json()
    assert first["call_id"] != second["call_id"]
    assert "अमन" in texts(consent(client, second["call_id"]).json())[0]
    assert "रिया" in texts(consent(client, first["call_id"]).json())[0]


def test_question_links_to_its_answer_or_a_no(client, story_id):  # noqa: F811
    first, second = ask(client, story_id).json(), ask(client, story_id).json()
    consent(client, first["call_id"])
    send(client, first["call_id"], 1)
    answer_story = end(client, first["call_id"]).json()["story_id"]
    consent(client, second["call_id"], False)
    first, second = questions(client, story_id)
    assert (first["call_status"], first["answer_story_id"]) == ("processing", answer_story)
    assert (second["call_status"], second["answer_story_id"]) == ("declined", None)


def test_only_topics_not_yet_discussed_are_kept(client, sarvam, tmp_path, story_id):  # noqa: F811
    old_call = client.get(f"/api/stories/{story_id}").json()["call_id"]
    assert read(client, old_call)["topics"] == ["बचपन", "शादी"]
    with connect(tmp_path) as db:
        db.execute("UPDATE turns SET text = 'मेरी शादी गाँव में हुई।' WHERE position = 1")
    assert read(client, ask(client, story_id).json()["call_id"])["topics"] == ["बचपन"]


@pytest.mark.parametrize(
    "changes", [{"text": "  "}, {"text": "a" * 301}, {"asked_by": ""}, {"asked_by": "a" * 101}]
)
def test_bad_questions_are_refused(client, story_id, translations, changes):  # noqa: F811
    assert ask(client, story_id, **changes).status_code == 422
    assert translations == []


def test_unknown_story(client, translations):  # noqa: F811
    assert ask(client, 999).status_code == 404
    assert translations == []


def test_story_deleted_while_the_question_is_translated(
    client,  # noqa: F811
    sarvam,  # noqa: F811
    tmp_path,
    story_id,  # noqa: F811
):
    def translate(text, source, target, formal=False):
        client.delete(f"/api/stories/{story_id}")
        return TRANSLATED

    sarvam.translate = translate
    assert ask(client, story_id).status_code == 404
    assert "कमला".encode() not in everything_on_disk(tmp_path)


def test_deleting_the_story_deletes_waiting_questions(client, tmp_path, story_id):  # noqa: F811
    waiting = ask(client, story_id).json()["call_id"]
    client.get(f"/api/calls/{waiting}/consent")
    assert (tmp_path / "audio" / f"call-{waiting}").exists()
    client.delete(f"/api/stories/{story_id}")
    after = everything_on_disk(tmp_path)
    for trace in ("कमला", "रिया", TRANSLATED, "What was your school like?"):
        assert trace.encode() not in after
    assert client.get(f"/api/calls/{waiting}").status_code == 404
    assert not (tmp_path / "audio" / f"call-{waiting}").exists()


def test_deleting_the_story_keeps_answers_already_given(client, story_id):  # noqa: F811
    question = ask(client, story_id).json()
    consent(client, question["call_id"])
    answer_story = end(client, question["call_id"]).json()["story_id"]
    client.delete(f"/api/stories/{story_id}")
    kept = client.get(f"/api/stories/{answer_story}").json()
    assert kept["elder_name"] == "कमला"


def test_deleting_the_answer_removes_its_question(client, story_id):  # noqa: F811
    question = ask(client, story_id).json()
    consent(client, question["call_id"])
    answer_story = end(client, question["call_id"]).json()["story_id"]
    client.delete(f"/api/stories/{answer_story}")
    assert questions(client, story_id) == []
    assert client.get(f"/api/stories/{story_id}").status_code == 200
