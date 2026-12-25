"""Tests for creating a call and saving consent, with made-up people."""

import base64
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from app import main
from app.config import Settings
from app.prompts.consent import build_consent_message
from app.sarvam_client import SarvamError, SpendLimitReached

NEW_CALL = {
    "elder_name": " नमूना ",
    "address_as": "दादी",
    "family_name": "Sample",
    "recipients": "Family",
    "topics": ["बचपन", "शादी"],
}


class FakeSarvam:
    def __init__(self):
        self.spoken = []
        self.error = None

    def next_question(self, messages):
        return "पहला सवाल?"

    def speak(self, text, language_code):
        self.spoken.append((text, language_code))
        if self.error:
            raise self.error
        return b"speech"


@pytest.fixture
def sarvam():
    return FakeSarvam()


@pytest.fixture
def client(tmp_path, sarvam):
    main.app.dependency_overrides[main.get_settings] = lambda: Settings(data_dir=tmp_path)
    main.app.dependency_overrides[main.get_client] = lambda: sarvam
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


@pytest.fixture
def call(client):
    response = client.post("/api/calls", json=NEW_CALL)
    assert response.status_code == 201
    return response.json()


def answer(client, call, agreed):
    return client.post(f"/api/calls/{call['id']}/consent", json={"agreed": agreed})


def read(client, call):
    return client.get(f"/api/calls/{call['id']}").json()


def test_new_call_is_saved_and_waits_for_consent(client, call):
    assert call["elder_name"] == "नमूना"
    assert call["address_as"] == "दादी"
    assert call["family_name"] == "Sample"
    assert call["recipients"] == "Family"
    assert call["topics"] == ["बचपन", "शादी"]
    assert call["language_code"] == "hi-IN"
    assert call["status"] == "created"
    assert call["consented_at"] is None
    assert read(client, call) == call


def test_topics_are_optional(client):
    details = {name: value for name, value in NEW_CALL.items() if name != "topics"}
    assert client.post("/api/calls", json=details).json()["topics"] == []


@pytest.mark.parametrize(
    "change",
    [
        {"elder_name": "   "},
        {"address_as": ""},
        {"family_name": "a" * 101},
        {"recipients": None},
        {"topics": ["topic"] * 11},
        {"topics": [" "]},
        {"language_code": "xx-IN"},
    ],
)
def test_bad_details_are_refused(client, change):
    assert client.post("/api/calls", json={**NEW_CALL, **change}).status_code == 422


@pytest.mark.parametrize("address_as", ["दादी", "दादी जी", " दादी "])
def test_consent_message_says_ji_once(address_as):
    message = build_consent_message(address_as=address_as, family_name="क", recipients="ख")
    assert message.startswith("नमस्ते दादी जी। ")


def test_consent_message_tells_the_elder_what_they_agree_to():
    message = build_consent_message(address_as="दादी", family_name="रोहन", recipients="परिवार")
    assert "एक एआई सहायक, कोई इंसान नहीं" in message
    assert "रोहन की इच्छा है" in message
    assert "रिकॉर्ड करूँगी" in message
    assert "सर्वम एआई" in message
    assert "परिवार के साथ साझा" in message
    assert "आप जब चाहें, हम रुक जाएँगे" in message
    assert "\n" not in message


def test_consent_message_is_spoken_without_starting_the_call(client, sarvam, call):
    response = client.get(f"/api/calls/{call['id']}/consent")
    assert response.status_code == 200
    message = response.json()["message"]
    assert message == build_consent_message(
        address_as="दादी", family_name="Sample", recipients="Family"
    )
    assert base64.b64decode(response.json()["audio"]) == b"speech"
    assert sarvam.spoken == [(message, "hi-IN")]
    assert read(client, call)["status"] == "created"


@pytest.mark.parametrize("error", [SarvamError("failed"), SpendLimitReached("limit")])
def test_consent_message_is_still_shown_when_it_cannot_be_spoken(client, sarvam, call, error):
    sarvam.error = error
    response = client.get(f"/api/calls/{call['id']}/consent")
    assert response.status_code == 200
    assert response.json()["message"]
    assert response.json()["audio"] is None


@pytest.mark.parametrize("agreed", [True, False])
def test_answered_call_does_not_pay_for_speech(client, sarvam, call, agreed):
    answer(client, call, agreed)
    sarvam.spoken.clear()
    assert client.get(f"/api/calls/{call['id']}/consent").status_code == 409
    assert sarvam.spoken == []


def test_yes_starts_the_call(client, call):
    response = answer(client, call, True)
    assert response.status_code == 200
    assert response.json()["status"] == "active"
    assert response.json()["consented_at"]
    assert response.json()["started_at"]
    assert read(client, call) == response.json()


def test_no_declines_the_call(client, call):
    response = answer(client, call, False)
    assert response.status_code == 200
    assert response.json()["status"] == "declined"
    assert response.json()["consented_at"] is None
    assert response.json()["started_at"] is None


@pytest.mark.parametrize("agreed", [True, False])
def test_first_answer_is_final(client, call, agreed):
    first = answer(client, call, agreed).json()
    assert answer(client, call, agreed).status_code == 200
    assert answer(client, call, not agreed).status_code == 409
    assert read(client, call) == first


@pytest.mark.parametrize("body", [{}, {"agreed": None}, {"agreed": "yes"}, {"agreed": 1}])
def test_only_a_clear_answer_counts(client, call, body):
    response = client.post(f"/api/calls/{call['id']}/consent", json=body)
    assert response.status_code == 422
    assert read(client, call)["status"] == "created"


def test_yes_and_no_at_the_same_time_cannot_both_count(client, call):
    with ThreadPoolExecutor(8) as pool:
        responses = pool.map(lambda agreed: answer(client, call, agreed), [True, False] * 4)
        statuses = sorted(response.status_code for response in responses)
    assert statuses == [200] * 4 + [409] * 4


def test_answer_changes_only_its_own_call(client, call):
    other = client.post("/api/calls", json=NEW_CALL).json()
    answer(client, call, True)
    assert read(client, other)["status"] == "created"


@pytest.mark.parametrize(("call_id", "status"), [("999", 404), ("0", 422), ("abc", 422)])
def test_unknown_calls(client, call_id, status):
    assert client.get(f"/api/calls/{call_id}").status_code == status
    assert client.get(f"/api/calls/{call_id}/consent").status_code == status
    response = client.post(f"/api/calls/{call_id}/consent", json={"agreed": True})
    assert response.status_code == status
