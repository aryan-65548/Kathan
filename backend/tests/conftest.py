"""Shared by all tests."""

import pytest

from app import main


@pytest.fixture(autouse=True)
def queued(monkeypatch):
    """Collect the stories that would be queued, so tests never touch real Redis."""
    call_ids = []
    monkeypatch.setattr(main, "queue_story", lambda redis_url, call_id: call_ids.append(call_id))
    return call_ids
