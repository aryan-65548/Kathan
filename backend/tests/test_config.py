"""Tests for reading settings, with made-up values."""

from app.config import load_settings


def test_values_from_file_and_environment_are_read_the_same_way(tmp_path, monkeypatch):
    for name in ("APP_PASSCODE", "SESSION_SECRET", "SPEND_LIMIT", "CHAT_MODEL"):
        monkeypatch.delenv(name, raising=False)
    file = tmp_path / ".env"
    file.write_text("# note\nAPP_PASSCODE=\"a $1 b\"\nSPEND_LIMIT=5\nCHAT_MODEL=\n")
    settings = load_settings(file)
    assert settings.app_passcode == "a $1 b"
    assert settings.spend_limit == 5
    assert settings.chat_model == "sarvam-105b-conversations"

    monkeypatch.setenv("APP_PASSCODE", "'from outside'")
    assert load_settings(file).app_passcode == "from outside"


def test_secrets_are_not_shown_when_printed(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSCODE", "made-up-passcode")
    assert "made-up-passcode" not in repr(load_settings(tmp_path / "missing"))
