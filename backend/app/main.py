import base64
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from app.audio import AudioError, prepare_for_transcription, save_original
from app.config import Settings, load_settings
from app.conversation import take_turn
from app.sarvam_client import SarvamClient, SarvamError, SpendLimitReached

# Three minutes of browser audio is normally well under 10 MB.
MAX_UPLOAD_BYTES = 25 * 1024 * 1024

app = FastAPI(title="Kathan")


@lru_cache
def get_settings() -> Settings:
    return load_settings()


# One shared client, so every request counts towards the same spending limit.
@lru_cache
def get_client(settings: Annotated[Settings, Depends(get_settings)]) -> SarvamClient:
    return SarvamClient(settings)


@app.get("/api/health")
def health():
    return {"status": "ok"}


# Temporary for Phase 1. Phase 2 replaces it with /api/calls/{id}/turns.
@app.post("/api/turns")
async def create_turn(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    client: Annotated[SarvamClient, Depends(get_client)],
):
    """Receive one recorded answer and return the next question.

    The request body is the recording itself. The question's WAV audio is sent
    back as base64, or as null if it could not be spoken.
    """
    recording = await _read_recording(request)
    content_type = request.headers.get("content-type", "")
    try:
        # These steps block, so they run outside the event loop.
        path = await run_in_threadpool(
            save_original, recording, content_type, settings.data_dir / "audio"
        )
        pieces = await run_in_threadpool(prepare_for_transcription, path)
        turn = await run_in_threadpool(take_turn, client, pieces)
    except AudioError as error:
        raise HTTPException(422, str(error)) from None
    except SpendLimitReached as error:
        raise HTTPException(503, str(error)) from None
    except SarvamError as error:
        raise HTTPException(502, str(error)) from None

    audio = turn.question_audio
    return {
        "recording_id": path.stem,
        "transcript": turn.transcript,
        "question": turn.question,
        "question_audio": base64.b64encode(audio).decode("ascii") if audio else None,
        "seconds": turn.seconds,
    }


async def _read_recording(request: Request) -> bytes:
    """Read the body, stopping as soon as it is too large."""
    recording = bytearray()
    async for chunk in request.stream():
        recording += chunk
        if len(recording) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "The recording is too large")
    return bytes(recording)
