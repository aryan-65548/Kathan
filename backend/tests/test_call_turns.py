"""Tests for a whole conversation, with a fake Sarvam client and made-up answers."""

import io
import threading
import time
import wave
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError as RedisConnectionError

from app import conversation, main
from app.config import Settings
from app.conversation import ASK_AGAIN, GOODBYE, OPENING_QUESTION, PREPARED_QUESTIONS
from app.db import connect
from app.sarvam_client import SarvamError, SpendLimitReached

FAILED = SarvamError("failed")
LIMIT = SpendLimitReached("limit")


class FakeSarvam:
    """Hears the texts in `heard`, in order. Set an error to make a step fail."""

    def __init__(self):
        self.heard = []
        self.transcribed = 0
        self.asked = []
        self.spoken = []
        self.reply = None
        self.errors = {}
        self.while_listening = lambda: None
        self.while_thinking = lambda: None
        self.while_speaking = lambda: None

    def transcribe(self, wav, language_code):
        self.while_listening()
        if "transcribe" in self.errors:
            raise self.errors["transcribe"]
        self.transcribed += 1
        return self.heard.pop(0) if self.heard else f"जवाब {self.transcribed}"

    def next_question(self, messages):
        self.asked.append(messages)
        self.while_thinking()
        if "question" in self.errors:
            raise self.errors["question"]
        return self.reply or f"सवाल {len(self.asked)}?"

    def speak(self, text, language_code):
        if "speak" in self.errors:
            raise self.errors["speak"]
        self.spoken.append(text)
        self.while_speaking()
        return b"RIFF " + text.encode()


def make_recording(number=1, seconds=0.5):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(16000)
        file.writeframes(bytes([number, 0]) * int(16000 * seconds))
    return buffer.getvalue()


@pytest.fixture
def sarvam():
    return FakeSarvam()


@pytest.fixture
def client(tmp_path, sarvam):
    main.app.dependency_overrides[main.get_settings] = lambda: Settings(data_dir=tmp_path)
    main.app.dependency_overrides[main.get_client] = lambda: sarvam
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


def new_call(client):
    details = {
        "elder_name": "कमला",
        "address_as": "दादी",
        "family_name": "रोहन",
        "recipients": "परिवार",
        "topics": ["बचपन", "शादी"],
    }
    return client.post("/api/calls", json=details).json()["id"]


def consent(client, call_id, agreed=True):
    return client.post(f"/api/calls/{call_id}/consent", json={"agreed": agreed})


@pytest.fixture
def call_id(client):
    """A call where Kathan has asked the first question."""
    call_id = new_call(client)
    assert consent(client, call_id).status_code == 200
    return call_id


def send(client, call_id, position, recording=None):
    return client.post(
        f"/api/calls/{call_id}/turns?position={position}",
        content=make_recording() if recording is None else recording,
        headers={"Content-Type": "audio/wav"},
    )


def end(client, call_id):
    return client.post(f"/api/calls/{call_id}/end")


def read(client, call_id):
    return client.get(f"/api/calls/{call_id}").json()


def texts(call):
    return [turn["text"] for turn in call["turns"]]


def recordings(tmp_path):
    return list((tmp_path / "audio").rglob("*.*"))


def set_minutes_used(tmp_path, minutes):
    with connect(tmp_path) as db:
        db.execute(
            "UPDATE calls SET started_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now', ?)",
            (f"-{minutes * 60:.0f} seconds",),
        )


# Consent


@pytest.mark.parametrize("agreed", [None, False], ids=["not asked", "said no"])
def test_nothing_is_kept_without_consent(client, sarvam, tmp_path, agreed):
    call_id = new_call(client)
    if agreed is not None:
        consent(client, call_id, agreed)
    assert send(client, call_id, 0).status_code == 409
    assert recordings(tmp_path) == []
    assert sarvam.transcribed == 0
    assert sarvam.asked == []
    assert read(client, call_id)["turns"] == []


def test_yes_makes_kathan_ask_the_first_question(client, sarvam, call_id):
    call = read(client, call_id)
    assert texts(call) == ["सवाल 1?"]
    assert call["turns"][0]["speaker"] == "kathan"
    prompt = sarvam.asked[0][0]["content"]
    assert "कमला, whom you call दादी जी" in prompt
    assert "suggested: बचपन, शादी" in prompt
    assert "remaining: 10 minutes" in prompt


def test_repeated_yes_asks_only_once(client, sarvam, call_id):
    assert texts(consent(client, call_id).json()) == ["सवाल 1?"]
    assert len(sarvam.asked) == 1


def test_conversation_opens_even_if_sarvam_fails(client, sarvam):
    sarvam.errors = {"question": FAILED, "speak": FAILED}
    call = consent(client, new_call(client)).json()
    assert call["status"] == "active"
    assert texts(call) == [OPENING_QUESTION]
    assert call["turns"][0]["has_audio"] is False


# Turns


def test_answers_and_replies_are_saved_and_remembered(client, sarvam, call_id):
    sarvam.heard = ["मेरी शादी गाँव में हुई।", "माँ ने पूरियाँ बनाईं।"]
    send(client, call_id, 1)
    call = send(client, call_id, 3).json()
    assert texts(call) == [
        "सवाल 1?",
        "मेरी शादी गाँव में हुई।",
        "सवाल 2?",
        "माँ ने पूरियाँ बनाईं।",
        "सवाल 3?",
    ]
    assert [turn["speaker"] for turn in call["turns"]] == [
        "kathan",
        "elder",
        "kathan",
        "elder",
        "kathan",
    ]
    assert sarvam.asked[-1][1:] == [
        {"role": "assistant", "content": "सवाल 1?"},
        {"role": "user", "content": "मेरी शादी गाँव में हुई।"},
        {"role": "assistant", "content": "सवाल 2?"},
        {"role": "user", "content": "माँ ने पूरियाँ बनाईं।"},
    ]
    assert "already covered: शादी\n" in sarvam.asked[-1][0]["content"]
    assert read(client, call_id) == call


def test_long_answer_is_joined_without_silent_pieces(client, sarvam, call_id, monkeypatch):
    # One piece at a time, so the fake hears them in order.
    monkeypatch.setattr(conversation, "MAX_PARALLEL_PIECES", 1)
    sarvam.heard = ["पहला", "", "तीसरा"]
    call = send(client, call_id, 1, make_recording(seconds=60)).json()
    assert sarvam.transcribed == 3
    assert texts(call)[1] == "पहला तीसरा"


def test_pieces_that_finish_late_stay_in_order():
    class SlowFirst:
        def transcribe(self, wav, language_code):
            if wav == b"1":
                time.sleep(0.05)
            return wav.decode()

    assert conversation._transcribe(SlowFirst(), [b"1", b"2", b"3"], "hi-IN") == "1 2 3"


def test_original_audio_can_be_played_back(client, call_id):
    recording = make_recording(7)
    turns = send(client, call_id, 1, recording).json()["turns"]
    response = client.get(f"/api/audio/{turns[1]['id']}")
    assert response.content == recording
    assert response.headers["cache-control"] == "no-store"
    assert client.get(f"/api/audio/{turns[2]['id']}").content == b"RIFF " + "सवाल 2?".encode()
    assert client.get("/api/audio/9999").status_code == 404


def test_same_answer_sent_again_is_not_saved_or_paid_twice(client, sarvam, tmp_path, call_id):
    first = send(client, call_id, 1).json()
    files = recordings(tmp_path)
    assert send(client, call_id, 1).json() == first
    assert sarvam.transcribed == 1
    assert len(sarvam.asked) == 2
    assert recordings(tmp_path) == files


def test_same_answer_sent_at_the_same_time_counts_once(client, sarvam, call_id):
    with ThreadPoolExecutor(5) as pool:
        responses = list(pool.map(lambda _: send(client, call_id, 1), range(5)))
    assert [response.status_code for response in responses] == [200] * 5
    assert len(read(client, call_id)["turns"]) == 3
    assert sarvam.transcribed == 1


@pytest.mark.parametrize("position", [0, 2, 5])
def test_wrong_position_is_refused(client, tmp_path, call_id, position):
    files = recordings(tmp_path)
    assert send(client, call_id, position).status_code == 409
    assert recordings(tmp_path) == files


def test_calls_do_not_mix(client, sarvam, call_id):
    other = new_call(client)
    consent(client, other)
    sarvam.heard = ["पहली दादी की बात"]
    send(client, call_id, 1)
    send(client, other, 1)
    assert "पहली दादी की बात" not in str(sarvam.asked[-1])
    assert "पहली दादी की बात" not in str(read(client, other))


# Failures


def test_answer_can_be_sent_again_after_listening_fails(client, sarvam, tmp_path, call_id):
    sarvam.errors = {"transcribe": FAILED}
    recording = make_recording(3)
    assert send(client, call_id, 1, recording).status_code == 502
    assert len(read(client, call_id)["turns"]) == 1
    assert recording in [file.read_bytes() for file in recordings(tmp_path)]
    sarvam.errors = {}
    assert len(send(client, call_id, 1, recording).json()["turns"]) == 3


def test_reply_is_made_later_if_it_was_lost(client, sarvam, tmp_path, call_id):
    send(client, call_id, 1)
    with connect(tmp_path) as db:
        db.execute("DELETE FROM turns WHERE position = 2")
    call = send(client, call_id, 1).json()
    assert len(call["turns"]) == 3
    assert sarvam.transcribed == 1


def test_broken_recording_is_refused(client, call_id):
    assert send(client, call_id, 1, b"not audio").status_code == 422
    assert send(client, call_id, 1, b"").status_code == 422
    assert len(read(client, call_id)["turns"]) == 1


def test_too_large_recording_is_refused(client, tmp_path, call_id, monkeypatch):
    monkeypatch.setattr(main, "MAX_UPLOAD_BYTES", 1000)
    files = recordings(tmp_path)
    assert send(client, call_id, 1, b"a" * 1001).status_code == 413
    assert recordings(tmp_path) == files


def test_prepared_questions_are_used_and_not_repeated(client, sarvam, call_id):
    sarvam.errors = {"question": FAILED}
    send(client, call_id, 1)
    call = send(client, call_id, 3).json()
    assert texts(call)[2::2] == PREPARED_QUESTIONS[:2]
    assert call["status"] == "active"


def test_unclear_answer_is_asked_again_once_then_moves_on(client, sarvam, call_id):
    sarvam.heard = ["", "", "अब साफ़ है"]
    for position in (1, 3, 5):
        call = send(client, call_id, position).json()
    assert texts(call)[2::2] == [ASK_AGAIN, PREPARED_QUESTIONS[0], "सवाल 2?"]
    # The AI sees only what was understood, with roles taking turns.
    assert sarvam.asked[-1][1:] == [
        {"role": "assistant", "content": f"सवाल 1? {PREPARED_QUESTIONS[0]}"},
        {"role": "user", "content": "अब साफ़ है"},
    ]


@pytest.mark.parametrize("step", ["transcribe", "question"])
def test_spending_limit_ends_the_call_politely(client, sarvam, tmp_path, call_id, step):
    sarvam.errors = {step: LIMIT, "speak": LIMIT}
    recording = make_recording(5)
    response = send(client, call_id, 1, recording)
    assert response.status_code == 200
    assert texts(response.json())[-1] == GOODBYE
    assert response.json()["status"] == "processing"
    assert recording in [file.read_bytes() for file in recordings(tmp_path)]


# Time limit


@pytest.mark.parametrize(("used", "left"), [(0, 9), (3.5, 6), (8.9, 1)])
def test_kathan_knows_the_time_left(client, sarvam, tmp_path, call_id, used, left):
    set_minutes_used(tmp_path, used)
    call = send(client, call_id, 1).json()
    assert f"remaining: {left} minutes" in sarvam.asked[-1][0]["content"]
    assert call["status"] == "active"


@pytest.mark.parametrize("used", [9.2, 60])
@pytest.mark.parametrize(
    ("reply", "error", "expected"),
    [
        ("बहुत धन्यवाद दादी जी।", None, "बहुत धन्यवाद दादी जी।"),
        ("और बताइए, फिर क्या हुआ?", None, GOODBYE),
        (None, FAILED, GOODBYE),
    ],
    ids=["thanks", "asks anyway", "fails"],
)
def test_time_limit_ends_with_thanks(
    client, sarvam, tmp_path, call_id, used, reply, error, expected
):
    set_minutes_used(tmp_path, used)
    sarvam.reply = reply
    sarvam.errors = {"question": error} if error else {}
    call = send(client, call_id, 1).json()
    assert texts(call)[1:] == ["जवाब 1", expected]
    assert call["status"] == "processing"
    assert call["ended_at"]
    assert send(client, call_id, 3).status_code == 409


# Stop


def test_stop_ends_the_call(client, tmp_path, call_id):
    call = end(client, call_id).json()
    assert call["status"] == "processing"
    assert call["ended_at"]
    assert end(client, call_id).json() == call
    files = recordings(tmp_path)
    assert send(client, call_id, 1).status_code == 409
    assert recordings(tmp_path) == files


@pytest.mark.parametrize("agreed", [None, False])
def test_call_that_never_started_cannot_be_stopped(client, agreed):
    call_id = new_call(client)
    if agreed is not None:
        consent(client, call_id, agreed)
    assert end(client, call_id).status_code == 409


@pytest.mark.parametrize(
    ("step", "asked", "spoken"),
    [("while_listening", 1, 1), ("while_thinking", 2, 1), ("while_speaking", 2, 2)],
)
def test_stop_does_not_wait_and_silences_kathan(client, sarvam, call_id, step, asked, spoken):
    working, release = threading.Event(), threading.Event()

    def pause():
        working.set()
        assert release.wait(5)

    setattr(sarvam, step, pause)
    with ThreadPoolExecutor(1) as pool:
        answer = pool.submit(send, client, call_id, 1)
        assert working.wait(5)
        # Kathan is still busy, but Stop works straight away.
        assert end(client, call_id).json()["status"] == "processing"
        assert not answer.done()
        release.set()
        call = answer.result(5).json()
    # The answer given before Stop is kept, and Kathan says nothing more.
    assert texts(call) == ["सवाल 1?", "जवाब 1"]
    assert call["status"] == "processing"
    # No later step is paid for. The first question already used one of each.
    assert len(sarvam.asked) == asked
    assert len(sarvam.spoken) == spoken


# Starting the story


def test_story_is_queued_only_when_the_call_ends(client, queued, call_id):
    send(client, call_id, 1)
    assert queued == []
    end(client, call_id)
    assert queued == [call_id]


def test_time_limit_queues_the_story(client, queued, tmp_path, call_id):
    set_minutes_used(tmp_path, 10)
    send(client, call_id, 1)
    assert queued == [call_id]


@pytest.mark.parametrize("fails", [False, True])
def test_story_waits_for_the_last_answer(client, sarvam, queued, call_id, fails):
    working, release = threading.Event(), threading.Event()

    def pause():
        working.set()
        assert release.wait(5)

    sarvam.while_listening = pause
    sarvam.errors = {"transcribe": FAILED} if fails else {}
    with ThreadPoolExecutor(1) as pool:
        answer = pool.submit(send, client, call_id, 1)
        assert working.wait(5)
        end(client, call_id)
        # Starting now would leave this answer out of the story.
        assert queued == []
        release.set()
        answer.result(5)
    assert queued == [call_id]


def test_story_is_queued_if_stopped_during_the_first_question(client, sarvam, queued):
    call_id = new_call(client)
    sarvam.while_thinking = lambda: end(client, call_id)
    consent(client, call_id)
    assert queued == [call_id]


def test_declined_call_has_no_story(client, queued):
    call_id = new_call(client)
    consent(client, call_id, False)
    end(client, call_id)
    assert queued == []


def test_stop_works_when_redis_is_down(client, monkeypatch, call_id):
    def fail(redis_url, call_id):
        raise RedisConnectionError

    monkeypatch.setattr(main, "queue_story", fail)
    response = end(client, call_id)
    assert response.status_code == 200
    assert response.json()["status"] == "processing"


def test_failed_story_can_be_tried_again(client, queued, tmp_path, call_id):
    ended_at = end(client, call_id).json()["ended_at"]
    with connect(tmp_path) as db:
        db.execute("UPDATE calls SET status = 'failed', ended_at = '2026-12-26T09:30:00Z'")
    call = end(client, call_id).json()
    assert ended_at
    assert call["status"] == "processing"
    assert call["ended_at"] == "2026-12-26T09:30:00Z"
    assert queued == [call_id, call_id]


def test_unknown_call(client):
    assert send(client, 999, 0).status_code == 404
    assert end(client, 999).status_code == 404


def test_limit_is_ten_minutes():
    assert conversation.CALL_MINUTES == 10
