import base64
import json
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

import fastapi
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, StrictBool, StringConstraints

from app.audio import AudioError, prepare_for_transcription, save_original
from app.config import Settings, load_settings
from app.conversation import (
    CallConflict,
    CallNotFound,
    answer_consent,
    answer_turn,
    end_call,
    read_call,
    take_turn,
)
from app.db import connect, create_tables
from app.prompts.consent import build_consent_message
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


# The tables are created the first time the database is needed.
@lru_cache
def get_data_dir(settings: Annotated[Settings, Depends(get_settings)]) -> Path:
    create_tables(settings.data_dir)
    return settings.data_dir


DataDir = Annotated[Path, Depends(get_data_dir)]
Client = Annotated[SarvamClient, Depends(get_client)]
RowId = Annotated[int, fastapi.Path(ge=1, le=2**63 - 1)]
ShortText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]


class NewCall(BaseModel):
    elder_name: ShortText
    address_as: ShortText
    family_name: ShortText
    recipients: ShortText
    topics: list[ShortText] = Field(default=[], max_length=10)
    # Other languages need their own consent message and prepared questions.
    language_code: Literal["hi-IN"] = "hi-IN"


class Consent(BaseModel):
    agreed: StrictBool


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.post("/api/calls", status_code=201)
def create_call(new: NewCall, data_dir: DataDir):
    """Save what the family entered. Nothing is recorded yet."""
    with connect(data_dir) as db:
        elder_id = db.execute(
            "INSERT INTO elders (name, address_as, language_code) VALUES (?, ?, ?)",
            (new.elder_name, new.address_as, new.language_code),
        ).lastrowid
        call_id = db.execute(
            "INSERT INTO calls (elder_id, family_name, topics, recipients) VALUES (?, ?, ?, ?)",
            (
                elder_id,
                new.family_name,
                json.dumps(new.topics, ensure_ascii=False),
                new.recipients,
            ),
        ).lastrowid
    return read_call(data_dir, call_id)


@app.get("/api/calls/{call_id}")
def get_call(call_id: RowId, data_dir: DataDir):
    """Return the call and its turns. A page also uses this to resume."""
    return read_call(data_dir, call_id)


@app.get("/api/calls/{call_id}/consent")
def get_consent_message(call_id: RowId, data_dir: DataDir, client: Client):
    """Return the consent message as text and speech.

    The WAV audio is base64, or null if it could not be spoken.
    """
    call = read_call(data_dir, call_id)
    if call["status"] != "created":
        raise HTTPException(409, "This call has already been answered")
    message = build_consent_message(
        address_as=call["address_as"],
        family_name=call["family_name"],
        recipients=call["recipients"],
    )
    try:
        audio = client.speak(message, call["language_code"])
    except SarvamError:
        audio = None
    return {"message": message, "audio": _to_base64(audio)}


@app.post("/api/calls/{call_id}/consent")
def save_consent(call_id: RowId, consent: Consent, data_dir: DataDir, client: Client):
    """Save the elder's Yes or No. After Yes, Kathan asks the first question."""
    return answer_consent(client, data_dir, call_id, consent.agreed)


@app.post("/api/calls/{call_id}/turns")
async def add_turn(
    call_id: RowId,
    position: Annotated[int, Query(ge=0, le=10_000)],
    request: Request,
    data_dir: DataDir,
    client: Client,
):
    """Receive one recorded answer and return the call with Kathan's reply.

    The request body is the recording itself. position is the number of turns the
    page already has, so sending the same answer twice is safe.
    """
    recording = await _read_recording(request)
    content_type = request.headers.get("content-type", "")
    # This blocks, so it runs outside the event loop.
    return await run_in_threadpool(
        answer_turn, client, data_dir, call_id, position, recording, content_type
    )


@app.post("/api/calls/{call_id}/end")
def stop_call(call_id: RowId, data_dir: DataDir):
    """Stop the call at once. This never waits for Sarvam."""
    return end_call(data_dir, call_id)


@app.get("/api/audio/{turn_id}")
def get_audio(turn_id: RowId, data_dir: DataDir):
    """Play the recording of one turn."""
    with connect(data_dir) as db:
        turn = db.execute("SELECT audio_path FROM turns WHERE id = ?", (turn_id,)).fetchone()
    path = data_dir / turn["audio_path"] if turn and turn["audio_path"] else None
    if path is None or not path.is_file():
        raise HTTPException(404, "This recording does not exist")
    # Family recordings must not stay behind in the browser's cache.
    return FileResponse(path, headers={"Cache-Control": "no-store"})


@app.exception_handler(CallNotFound)
@app.exception_handler(CallConflict)
@app.exception_handler(AudioError)
@app.exception_handler(SarvamError)
def show_problem(request: Request, error: Exception):
    statuses = {CallNotFound: 404, CallConflict: 409, AudioError: 422}
    return JSONResponse({"detail": str(error)}, statuses.get(type(error), 502))


# Temporary for Phase 1. Phase 2 replaces it with /api/calls/{id}/turns.
@app.post("/api/turns")
async def create_turn(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    client: Client,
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

    return {
        "recording_id": path.stem,
        "transcript": turn.transcript,
        "question": turn.question,
        "question_audio": _to_base64(turn.question_audio),
        "seconds": turn.seconds,
    }


def _to_base64(audio: bytes | None) -> str | None:
    return base64.b64encode(audio).decode("ascii") if audio else None


async def _read_recording(request: Request) -> bytes:
    """Read the body, stopping as soon as it is too large."""
    recording = bytearray()
    async for chunk in request.stream():
        recording += chunk
        if len(recording) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "The recording is too large")
    return bytes(recording)
