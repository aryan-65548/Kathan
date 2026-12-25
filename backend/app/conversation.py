"""The conversation: consent, turns, time limit and stopping."""

import hashlib
import json
import shutil
import sqlite3
import uuid
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from app.audio import prepare_for_transcription, save_original
from app.db import connect
from app.prompts.consent import add_ji, build_consent_message
from app.prompts.interviewer import build_interviewer_prompt
from app.sarvam_client import SarvamClient, SarvamError, SpendLimitReached

# From part B3 of prompt.md. Used when the AI cannot write a question.
PREPARED_QUESTIONS = [
    "फिर क्या हुआ?",
    "उस समय आपके साथ कौन था?",
    "आपके बचपन का घर कैसा था?",
    "आपको कौन सा त्योहार सबसे ज़्यादा याद है?",
    "आप अपने नाती-पोतों को क्या बताना चाहेंगे?",
]
# "Sorry, the sound was not clear. Could you please say it again?"
ASK_AGAIN = "माफ़ कीजिए, आवाज़ साफ़ नहीं आई। क्या आप फिर से बता सकते हैं?"

# "It was lovely to hear your stories. That is all for today. Thank you."
GOODBYE = "आपकी कहानियाँ सुनकर बहुत अच्छा लगा। आज के लिए इतना ही। बहुत-बहुत धन्यवाद।"
# "Hello, I am ready." Sent to the AI as the elder's first words, so that it opens
# the conversation. It is never saved.
OPENING_CUE = "नमस्ते, मैं तैयार हूँ।"
OPENING_QUESTION = "आपके बचपन का घर कैसा था?"

# "Hello. ... has sent a question for you."
FAMILY_QUESTION_OPENING = (
    "नमस्ते {address_as}। {asked_by} ने आपके लिए एक सवाल भेजा है। {question}"
)

CALL_MINUTES = 10
LANGUAGE_NAMES = {"hi-IN": "Hindi"}

MAX_PARALLEL_PIECES = 4


class CallNotFound(Exception):
    """There is no call with this id."""


class CallConflict(Exception):
    """The call is not in the right state for this."""


def read_call(data_dir: Path, call_id: int) -> dict:
    """Return everything about a call, including its turns in order."""
    with connect(data_dir) as db:
        return _read_call(db, call_id)


def speak_consent(
    client: SarvamClient, data_dir: Path, call_id: int
) -> tuple[str, bytes | None]:
    """Return the consent message and its audio, or None if it cannot be spoken.

    The audio is made once and kept with the call, so hearing it again is free.
    """
    call = read_call(data_dir, call_id)
    if call["status"] != "created":
        raise CallConflict("This call has already been answered")
    message = build_consent_message(
        address_as=call["address_as"],
        family_name=call["family_name"],
        recipients=call["recipients"],
    )
    # The name depends on the words, so another message is never played by mistake.
    name = hashlib.sha256(message.encode("utf-8")).hexdigest()[:16]
    path = audio_folder(data_dir, call_id) / f"consent-{name}.wav"
    if path.is_file():
        return message, path.read_bytes()
    try:
        audio = client.speak(message, call["language_code"])
    except SarvamError:
        return message, None
    path.parent.mkdir(parents=True, exist_ok=True)
    # Rename a finished file, so a crash cannot leave half a message.
    temporary = path.with_name(f"{uuid.uuid4().hex}.tmp")
    temporary.write_bytes(audio)
    temporary.replace(path)
    return message, audio


def answer_consent(client: SarvamClient, data_dir: Path, call_id: int, agreed: bool) -> dict:
    """Save the elder's Yes or No. The first answer is final. Yes starts the call."""
    if agreed:
        change = (
            "status = 'active',"
            " consented_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now'),"
            " started_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')"
        )
    else:
        change = "status = 'declined'"
    with connect(data_dir) as db:
        # Only a new call can change, so two answers at once cannot both count.
        changed = db.execute(
            f"UPDATE calls SET {change} WHERE id = ? AND status = 'created'", (call_id,)
        ).rowcount
        call = _read_call(db, call_id)
    # Tapping the same button twice is fine. Changing the answer is not.
    if (call["consented_at"] is not None) != agreed:
        raise CallConflict("This call already has a different answer")
    if not agreed:
        # Only the spoken consent message is there. After No, nothing stays.
        shutil.rmtree(audio_folder(data_dir, call_id), ignore_errors=True)
    if changed and agreed:
        with turn_lock(call_id):
            _open_conversation(client, data_dir, call)
    return read_call(data_dir, call_id)


def answer_turn(
    client: SarvamClient,
    data_dir: Path,
    call_id: int,
    position: int,
    recording: bytes,
    content_type: str,
) -> dict:
    """Save one answer, then Kathan's reply, and return the updated call.

    position is the number of turns the page has seen, so sending the same answer
    again returns the reply that was already made. Raises AudioError or SarvamError
    if the answer cannot be understood yet. The original recording is still kept.
    """
    with turn_lock(call_id):
        call = read_call(data_dir, call_id)
        turns = call["turns"]
        saved = turns[position] if position < len(turns) else None
        if position > len(turns) or (saved and saved["speaker"] != "elder"):
            raise CallConflict("The page is out of date")
        if saved and position + 1 < len(turns):
            return call
        # Nothing is saved without consent, or after the call has ended.
        if call["status"] != "active":
            if saved:
                return call
            raise CallConflict("This call is not active")

        limit_reached = False
        if not saved:
            folder = audio_folder(data_dir, call_id)
            path = save_original(recording, content_type, folder)
            pieces = prepare_for_transcription(path)
            try:
                transcript = _transcribe(client, pieces, call["language_code"])
            except SpendLimitReached:
                transcript = ""
                limit_reached = True
            _save_turn(data_dir, call_id, position, "elder", transcript, path)
            call = read_call(data_dir, call_id)
            # The elder may have tapped Stop while Kathan was listening.
            if call["status"] != "active":
                return call

        if limit_reached:
            reply, finished = GOODBYE, True
        else:
            reply, finished = _reply(client, call)
            # Do not pay to speak a reply that nobody will hear.
            call = read_call(data_dir, call_id)
            if call["status"] != "active":
                return call
        _say(client, data_dir, call, position + 1, reply)
        if finished:
            return end_call(data_dir, call_id)
        return read_call(data_dir, call_id)


def end_call(data_dir: Path, call_id: int) -> dict:
    """End an active call at once.

    Ending a finished call changes nothing. If its story failed, this is how the
    family tries again.
    """
    with connect(data_dir) as db:
        db.execute(
            "UPDATE calls SET status = 'processing',"
            " ended_at = coalesce(ended_at, strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))"
            " WHERE id = ? AND status IN ('active', 'failed')",
            (call_id,),
        )
        # The story exists from now on, so the family can see that it is coming.
        db.execute(
            "INSERT OR IGNORE INTO stories (call_id)"
            " SELECT id FROM calls WHERE id = ? AND status = 'processing'",
            (call_id,),
        )
        call = _read_call(db, call_id)
    if call["status"] in ("created", "declined"):
        raise CallConflict("This call has not started")
    return call


def story_can_start(data_dir: Path, call_id: int) -> bool:
    """True if the call has ended and no answer is still being saved.

    After Stop, the last answer may still be on its way. Whoever saves it checks
    this again afterwards, so the story never starts without it.
    """
    with connect(data_dir) as db:
        call = db.execute("SELECT status FROM calls WHERE id = ?", (call_id,)).fetchone()
    return (
        call is not None
        and call["status"] == "processing"
        and not turn_lock(call_id).locked()
    )


def _read_call(db: sqlite3.Connection, call_id: int) -> dict:
    call = db.execute(
        "SELECT calls.*, elders.name AS elder_name, elders.address_as, elders.language_code,"
        " stories.id AS story_id, family_questions.asked_by,"
        " family_questions.translated_text AS family_question"
        " FROM calls JOIN elders ON elders.id = calls.elder_id"
        " LEFT JOIN stories ON stories.call_id = calls.id"
        " LEFT JOIN family_questions ON family_questions.used_in_call_id = calls.id"
        " WHERE calls.id = ?",
        (call_id,),
    ).fetchone()
    if call is None:
        raise CallNotFound("This call does not exist")
    turns = db.execute(
        "SELECT id, position, speaker, text, audio_path IS NOT NULL AS has_audio"
        " FROM turns WHERE call_id = ? ORDER BY position",
        (call_id,),
    ).fetchall()
    return {
        **dict(call),
        "topics": json.loads(call["topics"]),
        "turns": [{**dict(turn), "has_audio": bool(turn["has_audio"])} for turn in turns],
    }


def _open_conversation(client: SarvamClient, data_dir: Path, call: dict) -> None:
    """Kathan asks the first question. A question from the family always comes first."""
    if call["family_question"]:
        # Fixed words, so the elder hears exactly what was asked and who asked it.
        opening = FAMILY_QUESTION_OPENING.format(
            address_as=add_ji(call["address_as"]),
            asked_by=call["asked_by"],
            question=call["family_question"],
        )
        _say(client, data_dir, call, 0, opening)
        return
    messages = [
        {"role": "system", "content": _prompt(call, CALL_MINUTES)},
        {"role": "user", "content": OPENING_CUE},
    ]
    try:
        question = client.next_question(messages)
    except SarvamError:
        question = OPENING_QUESTION
    _say(client, data_dir, call, 0, question)


def _transcribe(client: SarvamClient, pieces: list[bytes], language_code: str) -> str:
    """Transcribe the pieces in parallel and join them in order."""
    with ThreadPoolExecutor(MAX_PARALLEL_PIECES) as pool:
        texts = pool.map(lambda piece: client.transcribe(piece, language_code), pieces)
        return " ".join(text for text in texts if text)


def _reply(client: SarvamClient, call: dict) -> tuple[str, bool]:
    """Return Kathan's reply to the last answer, and whether it ends the call."""
    minutes_left = _minutes_left(call)
    finished = minutes_left < 1
    answers = [turn["text"] for turn in call["turns"] if turn["speaker"] == "elder"]

    if not answers[-1]:
        if finished:
            return GOODBYE, True
        # Ask for a repeat once. If that is unclear too, move on.
        if len(answers) > 1 and not answers[-2]:
            return _unused_question(call), False
        return ASK_AGAIN, False

    messages = [{"role": "system", "content": _prompt(call, minutes_left)}, *_messages(call)]
    try:
        reply = client.next_question(messages)
    except SpendLimitReached:
        return GOODBYE, True
    except SarvamError:
        return (GOODBYE if finished else _unused_question(call)), finished
    # Never end the call on a question that the elder cannot answer.
    if finished and "?" in reply:
        return GOODBYE, True
    return reply, finished


def _messages(call: dict) -> list[dict[str, str]]:
    """Return the conversation as chat messages, without the unclear parts."""
    messages = []
    for turn in call["turns"]:
        if not turn["text"] or turn["text"] == ASK_AGAIN:
            continue
        role = "assistant" if turn["speaker"] == "kathan" else "user"
        # Join neighbours, because chat models expect the roles to alternate.
        if messages and messages[-1]["role"] == role:
            messages[-1]["content"] += " " + turn["text"]
        else:
            messages.append({"role": role, "content": turn["text"]})
    return messages


def _unused_question(call: dict) -> str:
    """Return the first prepared question that Kathan has not asked in this call."""
    asked = " ".join(turn["text"] for turn in call["turns"] if turn["speaker"] == "kathan")
    for question in PREPARED_QUESTIONS:
        if question not in asked:
            return question
    return PREPARED_QUESTIONS[0]


def _prompt(call: dict, minutes_left: int) -> str:
    said = " ".join(turn["text"] for turn in call["turns"])
    return build_interviewer_prompt(
        elder_name=f"{call['elder_name']}, whom you call {add_ji(call['address_as'])}",
        language=LANGUAGE_NAMES[call["language_code"]],
        minutes_left=minutes_left,
        topics=call["topics"],
        covered_topics=[topic for topic in call["topics"] if topic in said],
        family_question=(
            f"{call['family_question']} (from {call['asked_by']}, already asked)"
            if call["family_question"]
            else ""
        ),
    )


def _minutes_left(call: dict) -> int:
    """Whole minutes left, so less than one minute is 0."""
    used = datetime.now(timezone.utc) - datetime.fromisoformat(call["started_at"])
    return max(0, int(CALL_MINUTES - used.total_seconds() / 60))


def _say(client: SarvamClient, data_dir: Path, call: dict, position: int, text: str) -> None:
    """Speak and save Kathan's words. Without audio, the page shows the text."""
    path = None
    try:
        audio = client.speak(text, call["language_code"])
        path = save_original(audio, "audio/wav", audio_folder(data_dir, call["id"]))
    except SarvamError:
        pass
    _save_turn(data_dir, call["id"], position, "kathan", text, path)


def _save_turn(
    data_dir: Path, call_id: int, position: int, speaker: str, text: str, path: Path | None
) -> None:
    audio_path = path.relative_to(data_dir).as_posix() if path else None
    with connect(data_dir) as db:
        # The elder's words are always kept. Kathan says nothing after Stop.
        db.execute(
            "INSERT INTO turns (call_id, position, speaker, text, audio_path)"
            " SELECT id, ?, ?, ?, ? FROM calls"
            " WHERE id = ? AND (status = 'active' OR ? = 'elder')",
            (position, speaker, text, audio_path, call_id, speaker),
        )


def audio_folder(data_dir: Path, call_id: int) -> Path:
    """Each call has its own folder, so everything in it can be deleted together."""
    return data_dir / "audio" / f"call-{call_id}"


_turn_locks: dict[int, threading.Lock] = {}
_turn_locks_guard = threading.Lock()


def turn_lock(call_id: int) -> threading.Lock:
    """One answer at a time per call, so a double send is not paid for twice."""
    with _turn_locks_guard:
        return _turn_locks.setdefault(call_id, threading.Lock())
