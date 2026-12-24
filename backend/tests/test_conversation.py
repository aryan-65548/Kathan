"""Tests for one turn, with a fake Sarvam client, so they never cost credits."""

import time

import pytest

from app.conversation import ASK_AGAIN, PREPARED_QUESTIONS, take_turn
from app.sarvam_client import SarvamError, SpendLimitReached

# Made-up pieces of audio, and what the fake client hears in each.
HEARD = {b"first": "एक", b"second": "दो", b"quiet": ""}


class FakeSarvam:
    def __init__(self, transcribe_error=None, question_error=None, speak_error=None):
        self.transcribe_error = transcribe_error
        self.question_error = question_error
        self.speak_error = speak_error
        self.messages = None

    def transcribe(self, wav, language_code):
        if self.transcribe_error:
            raise self.transcribe_error
        if wav == b"first":
            time.sleep(0.05)  # Finishes last, to prove the order is kept.
        return HEARD[wav]

    def next_question(self, messages):
        self.messages = messages
        if self.question_error:
            raise self.question_error
        return "फिर कहाँ गए?"

    def speak(self, text, language_code):
        if self.speak_error:
            raise self.speak_error
        return text.encode()


def asked(*questions):
    return [{"role": "assistant", "content": question} for question in questions]


def test_pieces_are_joined_in_order_and_silence_is_skipped():
    turn = take_turn(FakeSarvam(), [b"first", b"quiet", b"second"])
    assert turn.transcript == "एक दो"
    assert turn.question == "फिर कहाँ गए?"
    assert turn.question_audio == "फिर कहाँ गए?".encode()


def test_ai_gets_the_prompt_then_history_then_the_new_answer():
    sarvam = FakeSarvam()
    history = asked("आपका नाम?")
    take_turn(sarvam, [b"first"], history)
    assert sarvam.messages[0]["role"] == "system"
    assert "You are Kathan" in sarvam.messages[0]["content"]
    assert sarvam.messages[1:] == [*history, {"role": "user", "content": "एक"}]


def test_unclear_answer_is_asked_again_without_using_the_ai():
    sarvam = FakeSarvam()
    turn = take_turn(sarvam, [b"quiet"])
    assert turn.transcript == ""
    assert turn.question == ASK_AGAIN
    assert turn.question_audio == ASK_AGAIN.encode()
    assert sarvam.messages is None


@pytest.mark.parametrize(
    ("history", "expected"),
    [
        ([], PREPARED_QUESTIONS[0]),
        (asked(*PREPARED_QUESTIONS[:2]), PREPARED_QUESTIONS[2]),
        (asked(*PREPARED_QUESTIONS), PREPARED_QUESTIONS[0]),
    ],
    ids=["none asked", "two asked", "all asked"],
)
def test_prepared_question_is_used_when_the_ai_fails(history, expected):
    sarvam = FakeSarvam(question_error=SarvamError("failed"))
    turn = take_turn(sarvam, [b"first"], history)
    assert turn.question == expected
    assert turn.question_audio == expected.encode()


def test_question_stays_as_text_when_it_cannot_be_spoken():
    turn = take_turn(FakeSarvam(speak_error=SarvamError("failed")), [b"first"])
    assert turn.question == "फिर कहाँ गए?"
    assert turn.question_audio is None


@pytest.mark.parametrize(
    "errors",
    [
        {"transcribe_error": SarvamError("failed")},
        {"transcribe_error": SpendLimitReached("limit")},
        {"question_error": SpendLimitReached("limit")},
    ],
    ids=["cannot transcribe", "limit while listening", "limit while thinking"],
)
def test_errors_that_must_reach_the_caller(errors):
    with pytest.raises(SarvamError) as caught:
        take_turn(FakeSarvam(**errors), [b"first", b"second"])
    assert caught.value in errors.values()
