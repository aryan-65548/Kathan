import base64
import json
import sqlite3
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

import fastapi
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field, StrictBool, StringConstraints

from app.audio import AudioError, prepare_for_transcription, save_original
from app.config import Settings, load_settings
from app.conversation import take_turn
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
CallId = Annotated[int, fastapi.Path(ge=1, le=2**63 - 1)]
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
        return _read_call(db, call_id)


@app.get("/api/calls/{call_id}")
def get_call(call_id: CallId, data_dir: DataDir):
    with connect(data_dir) as db:
        return _read_call(db, call_id)


@app.get("/api/calls/{call_id}/consent")
def get_consent_message(
    call_id: CallId, data_dir: DataDir, client: Annotated[SarvamClient, Depends(get_client)]
):
    """Return the consent message as text and speech.

    The WAV audio is base64, or null if it could not be spoken.
    """
    with connect(data_dir) as db:
        call = _read_call(db, call_id)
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
def save_consent(call_id: CallId, consent: Consent, data_dir: DataDir):
    """Save the elder's Yes or No. The first answer is final for this call."""
    if consent.agreed:
        change = (
            "status = 'active',"
            " consented_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now'),"
            " started_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')"
        )
    else:
        change = "status = 'declined'"
    with connect(data_dir) as db:
        # Only a new call can change, so two answers at once cannot both count.
        db.execute(f"UPDATE calls SET {change} WHERE id = ? AND status = 'created'", (call_id,))
        call = _read_call(db, call_id)
    # Tapping the same button twice is fine. Changing the answer is not.
    if (call["consented_at"] is not None) != consent.agreed:
        raise HTTPException(409, "This call already has a different answer")
    return call


def _read_call(db: sqlite3.Connection, call_id: int) -> dict:
    row = db.execute(
        "SELECT calls.*, elders.name AS elder_name, elders.address_as, elders.language_code"
        " FROM calls JOIN elders ON elders.id = calls.elder_id WHERE calls.id = ?",
        (call_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "This call does not exist")
    return {**dict(row), "topics": json.loads(row["topics"])}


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
