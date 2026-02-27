import pytest

from backend.core.config import settings
from backend.core.gemini_live import (
    GeminiLiveSession,
    GeminiSetupError,
    GeminiStreamError,
)


class FailingConnectContext:
    async def __aenter__(self):
        raise RuntimeError(
            "models/gemini-2.0-flash-exp is not found for API version v1beta, "
            "or is not supported for bidiGenerateContent. Call ListMode"
        )

    async def __aexit__(self, exc_type, exc, tb):
        return False


@pytest.mark.asyncio
async def test_connect_classifies_unsupported_model_error(monkeypatch):
    session = GeminiLiveSession()
    monkeypatch.setattr(session, "_build_live_connect_context", FailingConnectContext)

    with pytest.raises(GeminiSetupError) as exc:
        await session.connect()

    assert exc.value.code == "gemini_model_unsupported"
    assert (
        "GEMINI_LIVE_MODEL=models/gemini-2.5-flash-native-audio-preview-12-2025"
        in exc.value.message
    )


@pytest.mark.asyncio
async def test_send_audio_reconnects_and_retries(monkeypatch):
    class FailingSession:
        async def send(self, **_kwargs):
            raise RuntimeError("keepalive ping timeout")

    class HealthySession:
        def __init__(self):
            self.payloads = []

        async def send(self, **kwargs):
            self.payloads.append(kwargs)

    session = GeminiLiveSession()
    session.session = FailingSession()
    recovered = HealthySession()
    reconnect_calls = {"count": 0}

    async def _fake_reconnect():
        reconnect_calls["count"] += 1
        session.session = recovered

    monkeypatch.setattr(settings, "GEMINI_LIVE_RECONNECT_ATTEMPTS", 2)
    monkeypatch.setattr(session, "_reconnect", _fake_reconnect)

    await session.send_audio(b"\x00\x01")

    assert reconnect_calls["count"] == 1
    assert recovered.payloads[-1]["input"]["data"] == b"\x00\x01"


@pytest.mark.asyncio
async def test_send_audio_raises_stream_error_when_reconnect_fails(monkeypatch):
    class FailingSession:
        async def send(self, **_kwargs):
            raise RuntimeError("connection closed")

    session = GeminiLiveSession()
    session.session = FailingSession()

    async def _failing_reconnect():
        raise GeminiStreamError(
            "gemini_stream_unavailable",
            "Gemini Live stream is unavailable after reconnect attempts.",
        )

    monkeypatch.setattr(settings, "GEMINI_LIVE_RECONNECT_ATTEMPTS", 1)
    monkeypatch.setattr(session, "_reconnect", _failing_reconnect)

    with pytest.raises(GeminiStreamError) as exc:
        await session.send_audio(b"\x00\x01")

    assert exc.value.code == "gemini_stream_unavailable"
