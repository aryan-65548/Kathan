"""Tests for receiving a recording. They use a temporary data folder."""

import io
import wave

import pytest
from fastapi.testclient import TestClient

from app import main
from app.config import Settings


@pytest.fixture
def client(tmp_path):
    main.app.dependency_overrides[main.get_settings] = lambda: Settings(data_dir=tmp_path)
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
def test_recording_is_saved_and_prepared(client, tmp_path, seconds, pieces):
    recording = make_wav(seconds)
    response = send(client, recording)
    assert response.status_code == 200
    assert response.json()["pieces"] == pieces
    saved = tmp_path / "audio" / f"{response.json()['recording_id']}.wav"
    assert saved.read_bytes() == recording
    assert saved_files(tmp_path) == [saved]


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
