"""Tests use made-up sounds, never real recordings. They need ffmpeg."""

import io
import random
import subprocess
import wave
from array import array

import pytest

from app import audio
from app.audio import SAMPLE_RATE, AudioError, prepare_for_transcription, save_original


def make_noise(seconds, pauses=()):
    """Loud noise with half a second of near silence around each pause."""
    generator = random.Random(1)
    samples = array("h", (generator.randint(-6000, 6000) for _ in range(seconds * SAMPLE_RATE)))
    for pause in pauses:
        for index in range(int((pause - 0.25) * SAMPLE_RATE), int((pause + 0.25) * SAMPLE_RATE)):
            samples[index] = generator.randint(-40, 40)
    return samples


def make_silence(seconds):
    return array("h", bytes(2 * seconds * SAMPLE_RATE))


def write_wav(path, samples):
    with wave.open(str(path), "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(SAMPLE_RATE)
        file.writeframes(samples.tobytes())
    return path


def read_wav(data):
    with wave.open(io.BytesIO(data)) as file:
        assert file.getframerate() == 16000
        assert file.getnchannels() == 1
        assert file.getsampwidth() == 2
        return array("h", file.readframes(file.getnframes()))


def seconds_of(piece):
    return len(read_wav(piece)) / SAMPLE_RATE


def run_ffmpeg(*arguments):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *map(str, arguments)], check=True)


@pytest.mark.parametrize(
    ("content_type", "extension"),
    [
        ("audio/webm;codecs=opus", ".webm"),
        ("audio/mp4", ".m4a"),
        ("AUDIO/OGG", ".ogg"),
        ("something/else", ".audio"),
        ("../../escape", ".audio"),
    ],
)
def test_original_is_saved_unchanged(tmp_path, content_type, extension):
    folder = tmp_path / "audio"
    path = save_original(b"exact bytes", content_type, folder)
    assert path.read_bytes() == b"exact bytes"
    assert path.suffix == extension
    assert path.parent == folder


def test_each_recording_gets_its_own_file(tmp_path):
    first = save_original(b"one", "audio/webm", tmp_path)
    second = save_original(b"two", "audio/webm", tmp_path)
    assert first != second
    assert first.read_bytes() == b"one"


def test_empty_recording_is_refused(tmp_path):
    with pytest.raises(AudioError, match="empty"):
        save_original(b"", "audio/webm", tmp_path)


@pytest.mark.parametrize(
    ("name", "options"),
    [
        # Like Chrome: WebM written live, in stereo at 48 kHz.
        ("chrome.webm", ["-ac", "2", "-ar", "48000", "-c:a", "libopus", "-live", "1"]),
        # Like Safari: MP4 written in fragments.
        ("safari.mp4", ["-ar", "44100", "-c:a", "aac", "-movflags", "frag_keyframe+empty_moov"]),
        ("firefox.ogg", ["-ar", "48000", "-c:a", "libopus"]),
    ],
)
def test_browser_formats_are_converted(tmp_path, name, options):
    source = tmp_path / name
    run_ffmpeg("-f", "lavfi", "-i", "sine=duration=3", *options, source)
    before = source.read_bytes()
    pieces = prepare_for_transcription(source)
    assert len(pieces) == 1
    assert seconds_of(pieces[0]) == pytest.approx(3, abs=0.15)
    assert max(read_wav(pieces[0])) > 1000
    assert source.read_bytes() == before


def test_long_answer_is_cut_at_pauses(tmp_path):
    source = write_wav(tmp_path / "long.wav", make_noise(60, pauses=[20, 41]))
    lengths = [seconds_of(piece) for piece in prepare_for_transcription(source)]
    assert lengths == pytest.approx([20, 21, 19], abs=0.25)


@pytest.mark.parametrize(
    "samples",
    [
        make_noise(28),
        make_silence(28) + array("h", [0]),
        make_noise(60),
        make_silence(180),
    ],
    ids=["exactly 28s", "just over 28s", "no pauses", "three minutes"],
)
def test_pieces_fit_the_limit_and_lose_nothing(tmp_path, samples):
    source = write_wav(tmp_path / "answer.wav", samples)
    pieces = prepare_for_transcription(source)
    joined = array("h")
    for piece in pieces:
        assert 1 <= seconds_of(piece) <= 28
        joined.extend(read_wav(piece))
    assert joined == samples


def test_too_long_answer_is_refused(tmp_path):
    source = write_wav(tmp_path / "long.wav", make_silence(200))
    with pytest.raises(AudioError, match="longer than 180 seconds"):
        prepare_for_transcription(source)


def test_answer_a_moment_over_the_limit_is_accepted(tmp_path):
    source = write_wav(tmp_path / "late.wav", make_silence(184))
    assert prepare_for_transcription(source)


def test_broken_recording_is_refused(tmp_path):
    source = save_original(b"not audio" * 100, "audio/webm", tmp_path)
    with pytest.raises(AudioError, match="could not be read"):
        prepare_for_transcription(source)


@pytest.mark.parametrize(
    "disguise",
    [
        "#EXTM3U\n#EXTINF:3,\n{target}\n#EXT-X-ENDLIST\n",
        "ffconcat version 1.0\nfile '{target}'\n",
    ],
    ids=["playlist", "concat list"],
)
def test_upload_cannot_open_other_files(tmp_path, disguise):
    # A plain file name matters: ffmpeg itself already refuses full paths.
    target = write_wav(tmp_path / "private.wav", make_noise(1))
    source = save_original(disguise.format(target=target.name).encode(), "audio/webm", tmp_path)
    with pytest.raises(AudioError):
        prepare_for_transcription(source)


def test_missing_ffmpeg_gives_a_clear_error(tmp_path, monkeypatch):
    source = write_wav(tmp_path / "answer.wav", make_silence(1))

    def not_found(*args, **kwargs):
        raise FileNotFoundError

    monkeypatch.setattr(audio.subprocess, "run", not_found)
    with pytest.raises(AudioError, match="not installed"):
        prepare_for_transcription(source)
