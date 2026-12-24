"""One turn of the conversation: listen, think, speak."""

import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from app.prompts.interviewer import build_interviewer_prompt
from app.sarvam_client import SarvamClient, SarvamError, SpendLimitReached

# Phase 1 is Hindi only. Phase 2 takes these from the call.
LANGUAGE = "Hindi"
LANGUAGE_CODE = "hi-IN"
MINUTES_LEFT = 10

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

MAX_PARALLEL_PIECES = 4


@dataclass(frozen=True)
class Turn:
    transcript: str  # Empty when no speech was understood.
    question: str
    question_audio: bytes | None  # None means show the question as text only.
    seconds: dict[str, float]  # How long each step took.


def take_turn(
    client: SarvamClient, pieces: list[bytes], history: list[dict[str, str]] | None = None
) -> Turn:
    """Turn one recorded answer into the next spoken question.

    history holds the earlier chat messages, oldest first. Raises SarvamError
    if the answer cannot be transcribed, so the same recording can be sent again.
    """
    history = history or []
    seconds = {}

    started = time.perf_counter()
    transcript = _transcribe(client, pieces)
    seconds["listening"] = _since(started)

    started = time.perf_counter()
    question = _next_question(client, history, transcript) if transcript else ASK_AGAIN
    seconds["thinking"] = _since(started)

    started = time.perf_counter()
    try:
        question_audio = client.speak(question, LANGUAGE_CODE)
    except SarvamError:
        question_audio = None
    seconds["speaking"] = _since(started)

    return Turn(transcript, question, question_audio, seconds)


def _transcribe(client: SarvamClient, pieces: list[bytes]) -> str:
    """Transcribe the pieces in parallel and join them in order."""
    with ThreadPoolExecutor(MAX_PARALLEL_PIECES) as pool:
        texts = pool.map(lambda piece: client.transcribe(piece, LANGUAGE_CODE), pieces)
        return " ".join(text for text in texts if text)


def _next_question(client: SarvamClient, history: list[dict[str, str]], transcript: str) -> str:
    prompt = build_interviewer_prompt(elder_name="", language=LANGUAGE, minutes_left=MINUTES_LEFT)
    messages = [
        {"role": "system", "content": prompt},
        *history,
        {"role": "user", "content": transcript},
    ]
    try:
        return client.next_question(messages)
    except SpendLimitReached:
        raise
    except SarvamError:
        return _prepared_question(history)


def _prepared_question(history: list[dict[str, str]]) -> str:
    """Return the first prepared question that has not been asked yet."""
    asked = {message["content"] for message in history if message["role"] == "assistant"}
    for question in PREPARED_QUESTIONS:
        if question not in asked:
            return question
    return PREPARED_QUESTIONS[0]


def _since(started: float) -> float:
    return round(time.perf_counter() - started, 2)
