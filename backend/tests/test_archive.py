"""Tests for the family's archive, with made-up stories."""

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from test_call_turns import (  # noqa: F401
    call_id,
    client,
    consent,
    end,
    make_recording,
    new_call,
    read,
    sarvam,
    send,
)

from app import archive, main
from app.config import Settings
from app.db import connect
from app.story import build_story


@pytest.fixture
def story_id(client, sarvam, tmp_path, call_id):  # noqa: F811
    """A finished story with two clear answers and one unclear answer between them."""
    sarvam.heard = ["मेरा घर गाँव में था।", "", "वहाँ नीम का पेड़ था।"]
    sarvam.translate_limit = 1000
    sarvam.translate = lambda text, source, target: f"EN {text}"
    sarvam.write_story = lambda messages: (
        '{"title": "Neem tree", "summary": "A home.", "quote": "वहाँ नीम का पेड़ था।"}'
    )
    for position in (1, 3, 5):
        send(client, call_id, position, make_recording(position))
    story_id = end(client, call_id).json()["story_id"]
    build_story(sarvam, tmp_path, call_id)
    return story_id


def everything_on_disk(tmp_path):
    return b"".join(file.read_bytes() for file in tmp_path.rglob("*") if file.is_file())


def test_story_shows_answers_next_to_translations(client, call_id, story_id):  # noqa: F811
    story = client.get(f"/api/stories/{story_id}").json()
    assert story["status"] == "ready"
    assert story["title"] == "Neem tree"
    assert story["quote"] == "वहाँ नीम का पेड़ था।"
    assert story["quote_translation"] == "EN वहाँ नीम का पेड़ था।"
    assert (story["elder_name"], story["address_as"]) == ("कमला", "दादी")
    assert [(answer["text"], answer["translation"]) for answer in story["answers"]] == [
        ("मेरा घर गाँव में था।", "EN मेरा घर गाँव में था।"),
        ("", None),
        ("वहाँ नीम का पेड़ था।", "EN वहाँ नीम का पेड़ था।"),
    ]
    assert story["answers"][0]["question"] == "सवाल 1?"
    turn_id = story["answers"][2]["turn_id"]
    assert client.get(f"/api/audio/{turn_id}").content == make_recording(5)


def test_story_is_visible_while_it_is_being_prepared(client, call_id):  # noqa: F811
    assert client.get("/api/stories").json() == []
    assert read(client, call_id)["story_id"] is None
    send(client, call_id, 1)
    story_id = end(client, call_id).json()["story_id"]
    story = client.get(f"/api/stories/{story_id}").json()
    assert story["status"] == "processing"
    assert story["title"] is None
    assert story["answers"][0]["translation"] is None
    listed = client.get("/api/stories").json()
    assert [(item["id"], item["status"]) for item in listed] == [(story_id, "processing")]


def test_archive_is_newest_first(client, story_id):  # noqa: F811
    other = new_call(client)
    consent(client, other)
    newest = end(client, other).json()["story_id"]
    listed = client.get("/api/stories").json()
    assert [item["id"] for item in listed] == [newest, story_id]
    assert listed[1]["title"] == "Neem tree"


def test_delete_removes_every_trace(client, tmp_path, call_id, story_id):  # noqa: F811
    words = "नीम का पेड़".encode()
    recording = make_recording(5)
    before = everything_on_disk(tmp_path)
    assert words in before
    assert recording in before
    turn_id = client.get(f"/api/stories/{story_id}").json()["answers"][2]["turn_id"]

    # Another open connection, like the worker's, keeps SQLite's side file alive.
    with connect(tmp_path) as other:
        other.execute("SELECT count(*) FROM calls").fetchone()
        assert client.delete(f"/api/stories/{story_id}").status_code == 204
        after = everything_on_disk(tmp_path)

    for trace in (words, recording, "कमला".encode(), b"Neem tree"):
        assert trace not in after
    assert not (tmp_path / "audio" / f"call-{call_id}").exists()
    for path in (f"stories/{story_id}", f"calls/{call_id}", f"audio/{turn_id}"):
        assert client.get(f"/api/{path}").status_code == 404
    assert client.get("/api/stories").json() == []
    assert client.delete(f"/api/stories/{story_id}").status_code == 404


def test_delete_leaves_other_stories_alone(client, tmp_path, story_id):  # noqa: F811
    other = new_call(client)
    consent(client, other)
    send(client, other, 1, make_recording(9))
    other_story = end(client, other).json()["story_id"]
    client.delete(f"/api/stories/{story_id}")
    kept = client.get(f"/api/stories/{other_story}").json()
    assert client.get(f"/api/audio/{kept['answers'][0]['turn_id']}").content == make_recording(9)
    assert kept["elder_name"] == "कमला"


def test_elder_with_another_call_is_kept(client, tmp_path, call_id, story_id):  # noqa: F811
    other = new_call(client)
    with connect(tmp_path) as db:
        db.execute(
            "UPDATE calls SET elder_id = (SELECT elder_id FROM calls WHERE id = ?) WHERE id = ?",
            (call_id, other),
        )
    client.delete(f"/api/stories/{story_id}")
    assert read(client, other)["elder_name"] == "कमला"


def test_story_stays_listed_if_files_cannot_be_deleted(
    client,  # noqa: F811
    monkeypatch,
    story_id,
):
    def fail(folder):
        raise PermissionError

    with monkeypatch.context() as patch:
        patch.setattr(archive.shutil, "rmtree", fail)
        with pytest.raises(PermissionError):
            client.delete(f"/api/stories/{story_id}")
    assert client.get(f"/api/stories/{story_id}").status_code == 200
    assert client.delete(f"/api/stories/{story_id}").status_code == 204


def test_answer_on_its_way_is_deleted_too(client, sarvam, tmp_path, call_id):  # noqa: F811
    working, release = threading.Event(), threading.Event()

    def pause():
        working.set()
        assert release.wait(5)

    sarvam.while_listening = pause
    with ThreadPoolExecutor(2) as pool:
        answer = pool.submit(send, client, call_id, 1, make_recording(8))
        assert working.wait(5)
        story_id = end(client, call_id).json()["story_id"]
        deleted = pool.submit(client.delete, f"/api/stories/{story_id}")
        # Deleting now would let the answer be saved afterwards, so it waits.
        with pytest.raises(TimeoutError):
            deleted.result(0.3)
        release.set()
        assert deleted.result(5).status_code == 204
        answer.result(5)
    assert make_recording(8) not in everything_on_disk(tmp_path)
    assert not (tmp_path / "audio" / f"call-{call_id}").exists()


@pytest.mark.parametrize(("minutes", "ended"), [(59, False), (61, True)])
def test_abandoned_call_becomes_a_story(
    client,  # noqa: F811
    queued,
    tmp_path,
    call_id,  # noqa: F811
    minutes,
    ended,
):
    send(client, call_id, 1)
    with connect(tmp_path) as db:
        db.execute(
            "UPDATE calls SET started_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now', ?)",
            (f"-{minutes} minutes",),
        )
    assert len(client.get("/api/stories").json()) == ended
    assert queued == ([call_id] if ended else [])
    assert read(client, call_id)["status"] == ("processing" if ended else "active")


def test_unknown_story(client):  # noqa: F811
    assert client.get("/api/stories/999").status_code == 404
    assert client.delete("/api/stories/999").status_code == 404


def test_consent_audio_is_paid_for_once_and_removed_after_no(
    client,  # noqa: F811
    sarvam,  # noqa: F811
    tmp_path,
):
    call_id = new_call(client)
    first = client.get(f"/api/calls/{call_id}/consent").json()
    assert first["audio"]
    assert client.get(f"/api/calls/{call_id}/consent").json() == first
    assert len(sarvam.spoken) == 1
    other = new_call(client)
    client.get(f"/api/calls/{other}/consent")
    assert len(sarvam.spoken) == 2
    consent(client, call_id, False)
    assert not (tmp_path / "audio" / f"call-{call_id}").exists()
    assert (tmp_path / "audio" / f"call-{other}").exists()


def test_the_app_does_not_cache_family_words(tmp_path):
    client = main.get_client(Settings(data_dir=tmp_path))
    client._write_cache("key", b"private")
    assert client._read_cache("key") is None
    assert not (tmp_path / "cache").exists()
