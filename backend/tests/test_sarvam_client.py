"""Tests use the real SDK on a fake network, so they never cost credits."""

import base64
import io
import json
import threading
import wave

import httpx
import pytest
from sarvamai import SarvamAI

from app import sarvam_client
from app.config import Settings
from app.db import connect
from app.sarvam_client import SarvamClient, SarvamError, SpendLimitReached

MESSAGES = [
    {"role": "system", "content": "You are Kathan."},
    {"role": "user", "content": "private family story"},
]


def make_wav(seconds):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16000)
        audio.writeframes(b"\0\0" * int(16000 * seconds))
    return buffer.getvalue()


def transcript_reply(text="नमस्ते"):
    return httpx.Response(200, json={"request_id": "1", "transcript": text})


def chat_reply(text="फिर क्या हुआ?", finish_reason="stop"):
    return httpx.Response(
        200,
        json={
            "id": "1",
            "created": 1,
            "model": "sarvam-105b-conversations",
            "object": "chat.completion",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": finish_reason,
                    "message": {"role": "assistant", "content": text},
                }
            ],
            "usage": {"prompt_tokens": 1000, "completion_tokens": 20, "total_tokens": 1020},
        },
    )


def speech_reply(audio):
    encoded = base64.b64encode(audio).decode()
    return httpx.Response(200, json={"request_id": "1", "audios": [encoded]})


def error_reply(status, code="some_error", headers=None):
    body = {"error": {"code": code, "message": "private family story"}}
    return httpx.Response(status, json=body, headers=headers)


@pytest.fixture
def waits(monkeypatch):
    """Record retry waits instead of sleeping."""
    recorded = []
    monkeypatch.setattr(sarvam_client.time, "sleep", recorded.append)
    return recorded


@pytest.fixture
def make_client(tmp_path, waits):
    """Build a client that gets these replies in order, repeating the last."""

    def build(*replies, spend_limit=100.0, use_cache=True, **settings_changes):
        requests = []

        def handle(request):
            requests.append(request)
            reply = replies[min(len(requests), len(replies)) - 1]
            if isinstance(reply, Exception):
                raise reply
            return reply

        settings = Settings(
            sarvam_api_key="fake",
            tts_speaker="test_hi_voice",
            data_dir=tmp_path,
            spend_limit=spend_limit,
            **settings_changes,
        )
        sdk = SarvamAI(
            api_subscription_key="fake",
            httpx_client=httpx.Client(transport=httpx.MockTransport(handle)),
        )
        return SarvamClient(settings, sdk, use_cache), requests

    return build


def test_transcribe_returns_text_and_records_cost(make_client):
    client, requests = make_client(transcript_reply(" नमस्ते "))
    assert client.transcribe(make_wav(5.2)) == "नमस्ते"
    assert requests[0].url.path == "/speech-to-text"
    assert b"saaras:v4" in requests[0].content
    # 5.2 seconds is counted as 6.
    assert client.estimated_spend() == pytest.approx(6 * 0.49 / 60)


@pytest.mark.parametrize("audio", [b"not a wav", make_wav(0), make_wav(31)])
def test_transcribe_rejects_bad_audio_without_calling(make_client, audio):
    client, requests = make_client(transcript_reply())
    with pytest.raises(ValueError):
        client.transcribe(audio)
    assert requests == []


def test_next_question_uses_v2_and_records_real_tokens(make_client):
    client, requests = make_client(chat_reply())
    assert client.next_question(MESSAGES) == "फिर क्या हुआ?"
    assert requests[0].url.path == "/v2/chat/completions"
    sent = json.loads(requests[0].content)
    assert sent["model"] == "sarvam-105b-conversations"
    assert sent["messages"] == MESSAGES
    assert sent["max_tokens"] == 120
    assert client.estimated_spend() == pytest.approx(0.0105)


@pytest.mark.parametrize("reply", [chat_reply(""), chat_reply("फिर", "length")])
def test_unusable_question_fails_but_is_still_counted(make_client, reply):
    client, _ = make_client(reply)
    with pytest.raises(SarvamError):
        client.next_question(MESSAGES)
    assert client.estimated_spend() > 0


def test_speak_returns_decoded_audio(make_client):
    audio = make_wav(1)
    client, requests = make_client(speech_reply(audio))
    assert client.speak("नमस्ते", pace=1.2) == audio
    assert requests[0].url.path == "/text-to-speech"
    sent = json.loads(requests[0].content)
    assert sent["model"] == "bulbul:v4-flash"
    assert sent["speaker"] == "test_hi_voice"
    assert sent["pace"] == 1.2
    assert client.estimated_spend() == pytest.approx(6 * 0.002)


@pytest.mark.parametrize("text", ["  ", "a" * 2501])
def test_speak_rejects_bad_text_without_calling(make_client, text):
    client, requests = make_client(speech_reply(b"audio"))
    with pytest.raises(ValueError):
        client.speak(text)
    assert requests == []


def test_write_story_asks_for_json_and_is_never_cached(make_client):
    client, requests = make_client(chat_reply('{"title": "a"}'))
    assert client.write_story(MESSAGES) == '{"title": "a"}'
    client.write_story(MESSAGES)
    assert len(requests) == 2
    assert requests[0].url.path == "/v2/chat/completions"
    sent = json.loads(requests[0].content)
    assert sent["model"] == "sarvam-105b"
    assert sent["response_format"] == {"type": "json_object"}
    assert sent["max_tokens"] == 4096
    assert client.estimated_spend() == pytest.approx(0.021)


@pytest.mark.parametrize("reply", [chat_reply(""), chat_reply('{"title', "length")])
def test_unusable_story_is_an_error(make_client, reply):
    client, _ = make_client(reply)
    with pytest.raises(SarvamError):
        client.write_story(MESSAGES)


def translation_reply(text="In my village."):
    body = {"request_id": "1", "translated_text": text, "source_language_code": "hi-IN"}
    return httpx.Response(200, json=body)


@pytest.mark.parametrize(
    ("model", "mode"),
    [("mayura:v1", "modern-colloquial"), ("sarvam-translate:v1", "formal")],
)
def test_translate_returns_text_and_records_cost(make_client, model, mode):
    client, requests = make_client(translation_reply(" In my village. "), translate_model=model)
    assert client.translate("मेरे गाँव में।", "hi-IN", "en-IN") == "In my village."
    assert client.translate("मेरे गाँव में।", "hi-IN", "en-IN") == "In my village."
    assert len(requests) == 1  # The repeat is free.
    assert requests[0].url.path == "/translate"
    sent = json.loads(requests[0].content)
    assert sent == {
        "input": "मेरे गाँव में।",
        "source_language_code": "hi-IN",
        "target_language_code": "en-IN",
        "model": model,
        "mode": mode,
    }
    assert client.estimated_spend() == pytest.approx(len("मेरे गाँव में।") * 0.002)


@pytest.mark.parametrize(
    ("model", "limit"), [("mayura:v1", 1000), ("sarvam-translate:v1", 2000)]
)
def test_translate_checks_the_length_first(make_client, model, limit):
    client, requests = make_client(translation_reply(), translate_model=model)
    for text in ("  ", "a" * (limit + 1)):
        with pytest.raises(ValueError):
            client.translate(text, "hi-IN", "en-IN")
    assert requests == []
    client.translate("a" * limit, "hi-IN", "en-IN")
    assert len(requests) == 1


@pytest.mark.parametrize(
    ("model", "source"), [("mayura:v1", "auto"), ("sarvam-translate:v1", "en-IN")]
)
def test_translate_can_be_formal_and_find_the_language(make_client, model, source):
    client, requests = make_client(translation_reply(), translate_model=model)
    client.translate("What was it like?", "auto", "hi-IN", formal=True)
    sent = json.loads(requests[0].content)
    assert (sent["mode"], sent["source_language_code"]) == ("formal", source)


def test_bad_translations_are_errors(make_client):
    client, _ = make_client(translation_reply(" "))
    with pytest.raises(SarvamError, match="empty"):
        client.translate("नमस्ते", "hi-IN", "en-IN")
    client, requests = make_client(translation_reply(), translate_model="unknown")
    with pytest.raises(SarvamError, match="TRANSLATE_MODEL"):
        client.translate("नमस्ते", "hi-IN", "en-IN")
    assert requests == []


def test_repeats_are_free(make_client):
    audio = make_wav(1)
    client, requests = make_client(transcript_reply(), chat_reply(), speech_reply(audio))
    first = (client.transcribe(audio), client.next_question(MESSAGES), client.speak("नमस्ते"))
    spent = client.estimated_spend()
    second = (client.transcribe(audio), client.next_question(MESSAGES), client.speak("नमस्ते"))
    assert first == second
    assert len(requests) == 3
    assert client.estimated_spend() == spent


def test_cache_can_be_turned_off(make_client, tmp_path):
    client, requests = make_client(transcript_reply(), use_cache=False)
    client.transcribe(make_wav(1))
    client.transcribe(make_wav(1))
    assert len(requests) == 2
    assert not (tmp_path / "cache").exists()


def test_temporary_errors_are_retried(make_client, waits):
    client, requests = make_client(
        error_reply(503), error_reply(429, headers={"Retry-After": "3"}), transcript_reply()
    )
    assert client.transcribe(make_wav(1)) == "नमस्ते"
    assert len(requests) == 3
    assert waits == [0.5, 3.0]


@pytest.mark.parametrize(
    ("reply", "attempts", "counted"),
    [
        (error_reply(500), 3, False),
        (httpx.ConnectError("offline"), 3, False),
        (error_reply(402), 1, False),
        (error_reply(403), 1, False),
        (error_reply(429, "seat_budget_exhausted_error"), 1, False),
        # Sarvam may have charged for these, so they count and are not repeated.
        (httpx.ReadTimeout("slow"), 1, True),
        (httpx.Response(200, text="private family story"), 1, True),
    ],
)
def test_failures(make_client, reply, attempts, counted):
    client, requests = make_client(reply)
    with pytest.raises(SarvamError) as caught:
        client.transcribe(make_wav(1))
    assert len(requests) == attempts
    assert (client.estimated_spend() > 0) == counted
    assert "private family story" not in str(caught.value)


def test_spend_limit_blocks_new_calls_but_not_cached_ones(make_client):
    client, requests = make_client(transcript_reply(), spend_limit=0.05)
    client.transcribe(make_wav(6))
    with pytest.raises(SpendLimitReached):
        client.transcribe(make_wav(5))
    assert client.transcribe(make_wav(6)) == "नमस्ते"
    assert len(requests) == 1


def test_parallel_calls_cannot_pass_the_spend_limit(make_client):
    client, requests = make_client(transcript_reply(), spend_limit=0.05, use_cache=False)
    audio = make_wav(6)
    blocked = []

    def call():
        try:
            client.transcribe(audio)
        except SpendLimitReached:
            blocked.append(True)

    threads = [threading.Thread(target=call) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(requests) == 1
    assert len(blocked) == 5


def test_usage_records_have_no_family_content(make_client, tmp_path):
    client, _ = make_client(chat_reply())
    client.next_question(MESSAGES)
    with connect(tmp_path) as db:
        records = [dict(row) for row in db.execute("SELECT * FROM api_usage")]
    assert len(records) == 1
    assert records[0]["product"] == "chat"
    assert records[0]["units"] == 1020
    assert "private family story" not in str(records)


def test_spend_is_shared_between_clients_and_survives_a_restart(make_client):
    first, _ = make_client(transcript_reply(), spend_limit=0.05)
    first.transcribe(make_wav(6))
    second, requests = make_client(transcript_reply(), spend_limit=0.05)
    assert second.estimated_spend() == pytest.approx(0.049)
    with pytest.raises(SpendLimitReached):
        second.transcribe(make_wav(5))
    assert requests == []


def test_speech_is_slightly_slow_by_default(make_client):
    client, requests = make_client(speech_reply(make_wav(1)))
    client.speak("नमस्ते")
    assert json.loads(requests[0].content)["pace"] == 0.9


def test_missing_key_gives_a_clear_error(tmp_path):
    client = SarvamClient(Settings(data_dir=tmp_path))
    with pytest.raises(SarvamError, match="SARVAM_API_KEY"):
        client.transcribe(make_wav(1))
