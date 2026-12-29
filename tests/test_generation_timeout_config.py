"""Slow CPU/GPU offload can explicitly exceed ten minutes without changing defaults."""

import pytest

from Backend.config import Settings
from Backend.generation_client import GenerationClient


def test_extended_generation_timeout_reaches_http_client(monkeypatch):
    monkeypatch.setenv("GENERATION_TIMEOUT_SECONDS", "1800")
    settings = Settings.from_env()
    calls = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, _limit):
            return b'{"ok": true}'

    def open_request(_request, *, timeout):
        calls.append(timeout)
        return Response()

    monkeypatch.setattr("Backend.generation_client.urllib.request.urlopen", open_request)
    assert GenerationClient(settings)._json("http://localhost/unused", {}) == {"ok": True}
    assert calls == [1800]


def test_generation_timeout_default_remains_ten_minutes(monkeypatch):
    monkeypatch.delenv("GENERATION_TIMEOUT_SECONDS", raising=False)
    assert Settings.from_env().generation_timeout_seconds == 600


def test_extended_generation_timeout_is_still_bounded(monkeypatch):
    monkeypatch.setenv("GENERATION_TIMEOUT_SECONDS", "1801")
    with pytest.raises(ValueError, match="GENERATION_TIMEOUT_SECONDS"):
        Settings.from_env()
