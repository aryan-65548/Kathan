"""Tests for one full turn, with a fake Sarvam client and a temporary data folder."""

import base64
import io
import wave

import pytest
from fastapi.testclient import TestClient

from app import main
from app.config import Settings
from app.sarvam_client import SarvamError, SpendLimitReached


class FakeSarvam:
    """Set an error on a step to make it fail."""

    def __init__(self):
        self.pieces = 0
        self.transcribe_error = None
        self.speak_error = None

    def transcribe(self, wav, language_code):
        self.pieces += 1
        if self.transcribe_error:
            raise self.transcribe_error
        return "नमस्ते"

    def next_question(self, messages):
        return "आप कैसे हैं?"

    def speak(self, text, language_code):
        if self.speak_error:
            raise self.speak_error
        return b"spoken: " + text.encode()


@pytest.fixture
def sarvam():
    return FakeSarvam()


@pytest.fixture
def client(tmp_path, sarvam):
    main.app.dependency_overrides[main.get_settings] = lambda: Settings(data_dir=tmp_path)
    main.app.dependency_overrides[main.get_client] = lambda: sarvam
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


def make_wav(seconds):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(16000)
        file.writeframes(bytes(2 * 16000 * seconds))
    return buffer.getvalue()


def send(client, recording):
    return client.post("/api/turns", content=recording, headers={"Content-Type": "audio/wav"})


def saved_files(tmp_path):
    return list(tmp_path.rglob("*.*"))


@pytest.mark.parametrize(("seconds", "pieces"), [(3, 1), (60, 3)])
def test_answer_is_saved_and_gets_a_question(client, sarvam, tmp_path, seconds, pieces):
    recording = make_wav(seconds)
    response = send(client, recording)
    assert response.status_code == 200
    body = response.json()
    assert sarvam.pieces == pieces
    assert body["transcript"] == " ".join(["नमस्ते"] * pieces)
    assert body["question"] == "आप कैसे हैं?"
    assert base64.b64decode(body["question_audio"]) == "spoken: आप कैसे हैं?".encode()
    assert set(body["seconds"]) == {"listening", "thinking", "speaking"}
    saved = tmp_path / "audio" / f"{body['recording_id']}.wav"
    assert saved.read_bytes() == recording
    assert saved_files(tmp_path) == [saved]


@pytest.mark.parametrize(
    ("error", "status"),
    [(SarvamError("Sarvam stt failed"), 502), (SpendLimitReached("Limit reached"), 503)],
)
def test_sarvam_failure_gives_an_error_but_keeps_the_answer(
    client, sarvam, tmp_path, error, status
):
    sarvam.transcribe_error = error
    recording = make_wav(1)
    response = send(client, recording)
    assert response.status_code == status
    assert response.json()["detail"] == str(error)
    assert [file.read_bytes() for file in saved_files(tmp_path)] == [recording]


def test_question_is_sent_as_text_when_it_cannot_be_spoken(client, sarvam):
    sarvam.speak_error = SarvamError("Sarvam tts failed")
    response = send(client, make_wav(1))
    assert response.status_code == 200
    assert response.json()["question"] == "आप कैसे हैं?"
    assert response.json()["question_audio"] is None


def test_broken_recording_gives_an_error_but_is_kept(client, tmp_path):
    response = send(client, b"not audio")
    assert response.status_code == 422
    assert response.json()["detail"] == "The recording could not be read"
    assert [file.read_bytes() for file in saved_files(tmp_path)] == [b"not audio"]


def test_empty_recording_is_refused(client, tmp_path):
    response = send(client, b"")
    assert response.status_code == 422
    assert response.json()["detail"] == "The recording is empty"
    assert saved_files(tmp_path) == []


def test_too_large_recording_is_refused(client, tmp_path, monkeypatch):
    monkeypatch.setattr(main, "MAX_UPLOAD_BYTES", 1000)
    assert send(client, b"a" * 1000).status_code == 422  # Allowed size, but not audio.
    before = saved_files(tmp_path)
    assert send(client, b"a" * 1001).status_code == 413
    assert saved_files(tmp_path) == before
