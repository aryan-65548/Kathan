"""Save recordings, convert them with ffmpeg, and split long answers."""

import io
import subprocess
import uuid
import wave
from array import array
from pathlib import Path

SAMPLE_RATE = 16000
BYTES_PER_SAMPLE = 2

MAX_ANSWER_SECONDS = 180
# The browser may stop a moment late, so allow a little extra.
EXTRA_SECONDS = 5

MAX_PIECE_SECONDS = 28
MIN_PIECE_SECONDS = 14
MIN_LAST_PIECE_SECONDS = 1
PAUSE_SECONDS = 0.3
STEP_SECONDS = 0.02

CONVERT_TIMEOUT_SECONDS = 60
# Only real recording formats. This keeps ffmpeg from opening playlists, which
# could point at other files.
ALLOWED_FORMATS = "matroska,webm,mov,mp4,ogg,wav,mp3,aac"

# Chrome and Firefox usually record WebM or Ogg, and Safari records MP4.
EXTENSIONS = {
    "audio/webm": ".webm",
    "audio/ogg": ".ogg",
    "audio/mp4": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/aac": ".aac",
    "audio/mpeg": ".mp3",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
}


class AudioError(Exception):
    """A recording could not be used."""


def save_original(recording: bytes, content_type: str, folder: Path) -> Path:
    """Save the recording exactly as received. Call this before anything else."""
    if not recording:
        raise AudioError("The recording is empty")
    mime_type = content_type.split(";")[0].strip().lower()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{uuid.uuid4().hex}{EXTENSIONS.get(mime_type, '.audio')}"
    # "x" refuses to overwrite an existing recording.
    with path.open("xb") as file:
        file.write(recording)
    return path


def prepare_for_transcription(source: Path) -> list[bytes]:
    """Return 16 kHz mono WAV pieces, in order. The source is not changed."""
    samples = _convert(source)
    if not samples:
        raise AudioError("The recording has no sound")
    if len(samples) > (MAX_ANSWER_SECONDS + EXTRA_SECONDS) * SAMPLE_RATE:
        raise AudioError(f"The recording is longer than {MAX_ANSWER_SECONDS} seconds")
    return [_to_wav(piece) for piece in _split(samples)]


def _convert(source: Path) -> array:
    """Decode any browser recording into 16 kHz mono samples."""
    command = [
        "ffmpeg",
        "-nostdin",
        "-loglevel", "error",
        "-protocol_whitelist", "file",
        "-format_whitelist", ALLOWED_FORMATS,
        "-i", f"file:{source}",
        "-map", "0:a:0",
        "-ac", "1",
        "-ar", str(SAMPLE_RATE),
        # Stop just past the limit, so a huge file cannot fill the memory.
        "-t", str(MAX_ANSWER_SECONDS + EXTRA_SECONDS + 1),
        "-f", "s16le",
        "-",
    ]  # fmt: skip
    try:
        result = subprocess.run(command, capture_output=True, timeout=CONVERT_TIMEOUT_SECONDS)
    except FileNotFoundError:
        raise AudioError("ffmpeg is not installed") from None
    except subprocess.TimeoutExpired:
        raise AudioError("Converting the recording took too long") from None
    if result.returncode != 0:
        raise AudioError("The recording could not be read")
    return array("h", result.stdout)


def _split(samples: array) -> list[array]:
    """Cut long audio at its quietest moments, so words stay whole."""
    pieces = []
    start = 0
    while len(samples) - start > MAX_PIECE_SECONDS * SAMPLE_RATE:
        earliest = start + MIN_PIECE_SECONDS * SAMPLE_RATE
        latest = min(
            start + MAX_PIECE_SECONDS * SAMPLE_RATE,
            len(samples) - MIN_LAST_PIECE_SECONDS * SAMPLE_RATE,
        )
        cut = _quietest_point(samples, earliest, latest)
        pieces.append(samples[start:cut])
        start = cut
    pieces.append(samples[start:])
    return pieces


def _quietest_point(samples: array, earliest: int, latest: int) -> int:
    """Return the middle of the quietest short stretch in this range."""
    step = int(STEP_SECONDS * SAMPLE_RATE)
    steps_per_pause = round(PAUSE_SECONDS / STEP_SECONDS)
    loudness = [
        sum(map(abs, samples[position : position + step]))
        for position in range(earliest, latest - step + 1, step)
    ]
    # When several stretches are equally quiet, use the last one.
    quietest = min(
        range(len(loudness) - steps_per_pause + 1),
        key=lambda index: (sum(loudness[index : index + steps_per_pause]), -index),
    )
    return earliest + quietest * step + steps_per_pause * step // 2


def _to_wav(samples: array) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(BYTES_PER_SAMPLE)
        audio.setframerate(SAMPLE_RATE)
        audio.writeframes(samples.tobytes())
    return buffer.getvalue()
