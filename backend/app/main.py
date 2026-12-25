import base64
import json
import logging
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

import fastapi
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, StrictBool, StringConstraints
from redis.exceptions import RedisError

from app.archive import (
    StoryNotFound,
    ask_back,
    delete_story,
    end_abandoned_calls,
    list_stories,
    read_story,
)
from app.audio import AudioError
from app.config import Settings, load_settings
from app.conversation import (
    CallConflict,
    CallNotFound,
    answer_consent,
    answer_turn,
    end_call,
    read_call,
    speak_consent,
    story_can_start,
)
from app.db import connect, create_tables
from app.sarvam_client import SarvamClient, SarvamError
from app.worker import queue_story

# Three minutes of browser audio is normally well under 10 MB.
MAX_UPLOAD_BYTES = 25 * 1024 * 1024

logger = logging.getLogger("uvicorn.error")

app = FastAPI(title="Kathan")


@lru_cache
def get_settings() -> Settings:
    return load_settings()


# One shared client, so every request counts towards the same spending limit.
@lru_cache
def get_client(settings: Annotated[Settings, Depends(get_settings)]) -> SarvamClient:
    # The cache would keep a family's words after their story is deleted.
    return SarvamClient(settings, use_cache=False)


# The tables are created the first time the database is needed.
@lru_cache
def get_data_dir(settings: Annotated[Settings, Depends(get_settings)]) -> Path:
    create_tables(settings.data_dir)
    return settings.data_dir


AppSettings = Annotated[Settings, Depends(get_settings)]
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


class NewQuestion(BaseModel):
    asked_by: ShortText
    text: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)
    ]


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
    message, audio = speak_consent(client, data_dir, call_id)
    return {"message": message, "audio": _to_base64(audio)}


@app.post("/api/calls/{call_id}/consent")
def save_consent(
    call_id: RowId, consent: Consent, data_dir: DataDir, client: Client, settings: AppSettings
):
    """Save the elder's Yes or No. After Yes, Kathan asks the first question."""
    try:
        return answer_consent(client, data_dir, call_id, consent.agreed)
    finally:
        # The call may have been stopped while Kathan prepared the question.
        _start_story(settings, call_id)


@app.post("/api/calls/{call_id}/turns")
async def add_turn(
    call_id: RowId,
    position: Annotated[int, Query(ge=0, le=10_000)],
    request: Request,
    data_dir: DataDir,
    client: Client,
    settings: AppSettings,
):
    """Receive one recorded answer and return the call with Kathan's reply.

    The request body is the recording itself. position is the number of turns the
    page already has, so sending the same answer twice is safe.
    """
    recording = await _read_recording(request)
    content_type = request.headers.get("content-type", "")

    def answer():
        try:
            return answer_turn(client, data_dir, call_id, position, recording, content_type)
        finally:
            # The time limit, or Stop during this answer, may have ended the call.
            _start_story(settings, call_id)

    # This blocks, so it runs outside the event loop.
    return await run_in_threadpool(answer)


@app.post("/api/calls/{call_id}/end")
def stop_call(call_id: RowId, data_dir: DataDir, settings: AppSettings):
    """Stop the call at once and start building the story. Never waits for Sarvam."""
    call = end_call(data_dir, call_id)
    _start_story(settings, call_id)
    return call


@app.get("/api/stories")
def get_stories(data_dir: DataDir, settings: AppSettings):
    """Return the archive, newest first."""
    for call_id in end_abandoned_calls(data_dir):
        _start_story(settings, call_id)
    return list_stories(data_dir)


@app.get("/api/stories/{story_id}")
def get_story(story_id: RowId, data_dir: DataDir):
    return read_story(data_dir, story_id)


@app.post("/api/stories/{story_id}/questions", status_code=201)
def ask_question(story_id: RowId, question: NewQuestion, data_dir: DataDir, client: Client):
    """Save a question from the family and the new call that it will open."""
    return ask_back(client, data_dir, story_id, question.asked_by, question.text)


@app.delete("/api/stories/{story_id}", status_code=204)
def remove_story(story_id: RowId, data_dir: DataDir):
    """Delete the story, the words and the recordings. This cannot be undone."""
    delete_story(data_dir, story_id)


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
@app.exception_handler(StoryNotFound)
@app.exception_handler(CallConflict)
@app.exception_handler(AudioError)
@app.exception_handler(SarvamError)
def show_problem(request: Request, error: Exception):
    statuses = {CallNotFound: 404, StoryNotFound: 404, CallConflict: 409, AudioError: 422}
    return JSONResponse({"detail": str(error)}, statuses.get(type(error), 502))


def _start_story(settings: Settings, call_id: int) -> None:
    """Queue the story if the call is over and complete."""
    if not story_can_start(settings.data_dir, call_id):
        return
    try:
        queue_story(settings.redis_url, call_id)
    except RedisError:
        # Nothing is lost. The worker picks the call up when it next starts.
        logger.warning("Redis is not reachable, so the story of call %s must wait", call_id)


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
