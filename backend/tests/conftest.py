"""Shared by all tests."""

import pytest

from app import auth, main
from app.config import Settings


@pytest.fixture(autouse=True)
def queued(monkeypatch):
    """Collect the stories that would be queued, so tests never touch real Redis."""
    call_ids = []
    monkeypatch.setattr(main, "queue_story", lambda redis_url, call_id: call_ids.append(call_id))
    return call_ids


@pytest.fixture(autouse=True)
def no_real_data(monkeypatch, tmp_path):
    """Even a mistake in a test can only reach an empty folder, never real stories."""
    monkeypatch.setattr(main, "load_settings", lambda: Settings(data_dir=tmp_path / "unused"))
    caches = (main.get_settings, main.get_client, main.get_data_dir)
    for cached in caches:
        cached.cache_clear()
    yield
    for cached in caches:
        cached.cache_clear()


@pytest.fixture(autouse=True)
def signed_in(monkeypatch, request):
    """Open the gate, except in test_auth.py, which tests the gate itself."""
    if request.module.__name__ != "test_auth":
        monkeypatch.setattr(auth, "is_signed_in", lambda settings, cookie: True)
