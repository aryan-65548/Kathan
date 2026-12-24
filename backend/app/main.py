from functools import lru_cache
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from app.audio import AudioError, prepare_for_transcription, save_original
from app.config import Settings, load_settings

# Three minutes of browser audio is normally well under 10 MB.
MAX_UPLOAD_BYTES = 25 * 1024 * 1024

app = FastAPI(title="Kathan")


@lru_cache
def get_settings() -> Settings:
    return load_settings()


@app.get("/api/health")
def health():
    return {"status": "ok"}


# Temporary for Phase 1. Phase 2 replaces it with /api/calls/{id}/turns.
@app.post("/api/turns")
async def create_turn(request: Request, settings: Annotated[Settings, Depends(get_settings)]):
    """Receive one recorded answer. The request body is the recording itself."""
    recording = await _read_recording(request)
    content_type = request.headers.get("content-type", "")
    try:
        # These steps block, so they run outside the event loop.
        path = await run_in_threadpool(
            save_original, recording, content_type, settings.data_dir / "audio"
        )
        pieces = await run_in_threadpool(prepare_for_transcription, path)
    except AudioError as error:
        raise HTTPException(422, str(error)) from None
    return {"recording_id": path.stem, "pieces": len(pieces)}


async def _read_recording(request: Request) -> bytes:
    """Read the body, stopping as soon as it is too large."""
    recording = bytearray()
    async for chunk in request.stream():
        recording += chunk
        if len(recording) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "The recording is too large")
    return bytes(recording)
