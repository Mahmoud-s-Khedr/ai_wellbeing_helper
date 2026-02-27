import asyncio
import base64
import json

import pytest

from backend import main
from backend.core.crisis import CrisisAnalysisResult
from backend.core.gemini_live import GeminiSetupError, GeminiStreamError


class DummyWebSocket:
    def __init__(self):
        self.messages = []
        self.binary_messages = []
        self.closed_code = None
        self._incoming = asyncio.Queue()

    async def send_json(self, payload):
        self.messages.append(payload)

    async def send_bytes(self, payload):
        self.binary_messages.append(payload)

    async def receive(self):
        return await self._incoming.get()

    async def queue_text(self, payload):
        await self._incoming.put({"text": payload})

    async def queue_bytes(self, payload):
        await self._incoming.put({"bytes": payload})

    async def close(self, code=None):
        self.closed_code = code


class OneShotWebSocket(DummyWebSocket):
    def __init__(self, setup_payload: str):
        super().__init__()
        self.setup_payload = setup_payload
        self._first_receive = True

    async def receive(self):
        if self._first_receive:
            self._first_receive = False
            return {"text": self.setup_payload}
        await asyncio.sleep(0.05)
        return {"text": ""}


class FakeSession:
    def __init__(self):
        self.audio_queue = asyncio.Queue()
        self.text_queue = asyncio.Queue()
        self.collected_text = ["model response"]
        self.sent_text = []
        self.sent_images = []
        self.end_of_turn_count = 0
        self.connected = False
        self.config = None

    async def connect(self):
        self.connected = True

    async def close(self):
        self.connected = False

    async def send_audio(self, _pcm):
        return None

    async def send_text(self, text, end_of_turn=True):
        self.sent_text.append((text, end_of_turn))

    async def send_image(self, frame_bytes, mime_type):
        self.sent_images.append((frame_bytes, mime_type))

    async def send_end_of_turn(self):
        self.end_of_turn_count += 1

    async def get_next_audio_chunk(self):
        return await self.audio_queue.get()


@pytest.fixture
def handler_factory(monkeypatch):
    monkeypatch.setattr(main.settings, "AUTH_MODE", "firebase")
    monkeypatch.setattr(main, "GeminiLiveSession", FakeSession)

    def _make():
        ws = DummyWebSocket()
        return ws, main.SessionHandler(ws)

    return _make


async def _configure_valid_setup(monkeypatch):
    monkeypatch.setattr(main.settings, "AUTH_MODE", "firebase")

    async def _valid_token(_token):
        return {"uid": "user_123"}

    async def _profile(_user_id):
        return {}

    async def _log_session(*_args, **_kwargs):
        return None

    monkeypatch.setattr(main, "GeminiLiveSession", FakeSession)
    monkeypatch.setattr(main, "verify_token_async", _valid_token)
    monkeypatch.setattr(main, "get_user_profile", _profile)
    monkeypatch.setattr(main, "log_session", _log_session)


@pytest.mark.asyncio
async def test_setup_requires_token(handler_factory):
    ws, handler = handler_factory()

    await handler.handle_setup({"consent": False})

    assert ws.messages[0]["code"] == "auth_missing"
    assert ws.closed_code == 1008
    assert handler.session_connected is False


@pytest.mark.asyncio
async def test_setup_rejects_invalid_token(monkeypatch):
    monkeypatch.setattr(main.settings, "AUTH_MODE", "firebase")

    async def _invalid_token(_token):
        return None

    monkeypatch.setattr(main, "GeminiLiveSession", FakeSession)
    ws = DummyWebSocket()
    handler = main.SessionHandler(ws)
    monkeypatch.setattr(main, "verify_token_async", _invalid_token)

    await handler.handle_setup({"token": "bad-token", "consent": False})

    assert ws.messages[0]["code"] == "auth_failed"
    assert ws.closed_code == 1008
    assert handler.session_connected is False


def test_session_not_allocated_before_setup():
    ws = DummyWebSocket()
    handler = main.SessionHandler(ws)

    assert handler.session is None


@pytest.mark.asyncio
async def test_end_session_rejects_identity_override(monkeypatch):
    summary_called = False

    async def _summary(*_args, **_kwargs):
        nonlocal summary_called
        summary_called = True
        return {"summary_bullets": [], "calm_plan": [], "next_action": ""}

    monkeypatch.setattr(main, "GeminiLiveSession", FakeSession)
    ws = DummyWebSocket()
    handler = main.SessionHandler(ws)
    handler.session = FakeSession()
    handler.session_connected = True
    handler.user_id = "user_123"
    monkeypatch.setattr(main, "generate_session_summary", _summary)

    await handler.handle_end_session({"user_id": "victim_uid"})

    assert ws.messages[0]["code"] == "principal_mismatch"
    assert summary_called is False


@pytest.mark.asyncio
async def test_dispatch_rejects_unknown_message_type(monkeypatch):
    monkeypatch.setattr(main, "GeminiLiveSession", FakeSession)
    ws = DummyWebSocket()
    handler = main.SessionHandler(ws)
    handler.session_connected = True

    await handler.dispatch("unknown_type", {})

    assert ws.messages[0]["code"] == "unsupported_message_type"


@pytest.mark.asyncio
async def test_text_crisis_detection_runs_on_user_input(monkeypatch):
    async def _crisis(_text):
        return True

    monkeypatch.setattr(main, "GeminiLiveSession", FakeSession)
    ws = DummyWebSocket()
    handler = main.SessionHandler(ws)
    handler.session = FakeSession()
    handler.session_connected = True
    monkeypatch.setattr(main, "analyze_for_crisis", _crisis)

    await handler.handle_text({"text": "I want to hurt myself"})

    assert {"type": "crisis_detected"} in ws.messages
    assert handler.session.sent_text == [("I want to hurt myself", True)]


@pytest.mark.asyncio
async def test_speech_transcript_interim_chunk_does_not_call_crisis(monkeypatch):
    crisis_calls = []

    async def _crisis(_text):
        crisis_calls.append(_text)
        return CrisisAnalysisResult(is_crisis=True)

    monkeypatch.setattr(main, "GeminiLiveSession", FakeSession)
    ws = DummyWebSocket()
    handler = main.SessionHandler(ws)
    handler.session = FakeSession()
    handler.session_connected = True
    monkeypatch.setattr(main, "analyze_for_crisis", _crisis)

    await handler.handle_text(
        {
            "type": "text",
            "text": "I do not want to live",
            "source": "speech_transcript",
            "is_final": False,
        }
    )

    assert crisis_calls == []
    assert {"type": "crisis_detected"} not in ws.messages
    assert handler.session.sent_text == []


@pytest.mark.asyncio
async def test_speech_transcript_final_chunk_triggers_crisis(monkeypatch):
    crisis_calls = []

    async def _crisis(_text):
        crisis_calls.append(_text)
        return CrisisAnalysisResult(is_crisis=True)

    monkeypatch.setattr(main, "GeminiLiveSession", FakeSession)
    ws = DummyWebSocket()
    handler = main.SessionHandler(ws)
    handler.session = FakeSession()
    handler.session_connected = True
    monkeypatch.setattr(main, "analyze_for_crisis", _crisis)

    await handler.handle_text(
        {
            "type": "text",
            "text": "I do not want",
            "source": "speech_transcript",
            "is_final": False,
        }
    )
    await handler.handle_text(
        {
            "type": "text",
            "text": "to live anymore",
            "source": "speech_transcript",
            "is_final": True,
        }
    )

    assert crisis_calls == ["to live anymore"]
    assert {"type": "crisis_detected"} in ws.messages
    assert handler.session.sent_text == []


@pytest.mark.asyncio
async def test_end_of_turn_flushes_remaining_interim_transcript(monkeypatch):
    crisis_calls = []

    async def _crisis(_text):
        crisis_calls.append(_text)
        return CrisisAnalysisResult(is_crisis=True)

    monkeypatch.setattr(main, "GeminiLiveSession", FakeSession)
    ws = DummyWebSocket()
    handler = main.SessionHandler(ws)
    handler.session = FakeSession()
    handler.session_connected = True
    monkeypatch.setattr(main, "analyze_for_crisis", _crisis)

    await handler.handle_text(
        {
            "type": "text",
            "text": "I can't do this",
            "source": "speech_transcript",
            "is_final": False,
        }
    )
    await handler.handle_end_of_turn()

    assert crisis_calls == ["I can't do this"]
    assert {"type": "crisis_detected"} in ws.messages
    assert handler.session.end_of_turn_count == 1


@pytest.mark.asyncio
async def test_setup_consent_false_disables_persistence(monkeypatch):
    summary_calls = []
    calm_card_calls = []
    log_calls = 0

    async def _summary(*, session_text, user_id, persist, session_id=None):
        summary_calls.append(
            {
                "session_text": session_text,
                "user_id": user_id,
                "persist": persist,
                "session_id": session_id,
            }
        )
        return {"summary_bullets": [], "calm_plan": [], "next_action": ""}

    async def _calm_card(_summary_data, _session_id, upload=True):
        calm_card_calls.append(upload)
        return "data:text/html;base64,abc"

    async def _log_session(*_args, **_kwargs):
        nonlocal log_calls
        log_calls += 1

    await _configure_valid_setup(monkeypatch)
    monkeypatch.setattr(main, "log_session", _log_session)
    monkeypatch.setattr(main, "generate_session_summary", _summary)
    monkeypatch.setattr(main, "generate_calm_card", _calm_card)

    ws = DummyWebSocket()
    handler = main.SessionHandler(ws)
    await handler.handle_setup({"token": "valid-token", "consent": False})
    await handler.handle_end_session({})

    assert log_calls == 0
    assert summary_calls[0]["persist"] is False
    assert summary_calls[0]["session_id"] == handler.session_id
    assert calm_card_calls == [False]
    await handler.cleanup()


@pytest.mark.asyncio
async def test_setup_consent_true_enables_persistence(monkeypatch):
    summary_calls = []
    calm_card_calls = []
    log_calls = 0

    async def _summary(*, session_text, user_id, persist, session_id=None):
        summary_calls.append(
            {
                "session_text": session_text,
                "user_id": user_id,
                "persist": persist,
                "session_id": session_id,
            }
        )
        return {"summary_bullets": [], "calm_plan": [], "next_action": ""}

    async def _calm_card(_summary_data, _session_id, upload=True):
        calm_card_calls.append(upload)
        return "https://example.com/card"

    async def _profile(_user_id):
        return {"tone": "calm"}

    async def _log_session(*_args, **_kwargs):
        nonlocal log_calls
        log_calls += 1

    async def _valid_token(_token):
        return {"uid": "user_123"}

    monkeypatch.setattr(main, "GeminiLiveSession", FakeSession)
    monkeypatch.setattr(main, "verify_token_async", _valid_token)
    monkeypatch.setattr(main, "get_user_profile", _profile)
    monkeypatch.setattr(main, "log_session", _log_session)
    monkeypatch.setattr(main, "generate_session_summary", _summary)
    monkeypatch.setattr(main, "generate_calm_card", _calm_card)

    ws = DummyWebSocket()
    handler = main.SessionHandler(ws)
    await handler.handle_setup({"token": "valid-token", "consent": True})
    await handler.handle_end_session({})

    assert log_calls == 1
    assert summary_calls[0]["persist"] is True
    assert summary_calls[0]["session_id"] == handler.session_id
    assert calm_card_calls == [True]
    await handler.cleanup()


@pytest.mark.asyncio
async def test_setup_local_auth_accepts_missing_token(monkeypatch):
    monkeypatch.setattr(main.settings, "AUTH_MODE", "local_dev")
    monkeypatch.setattr(main, "GeminiLiveSession", FakeSession)

    ws = DummyWebSocket()
    handler = main.SessionHandler(ws)
    await handler.handle_setup({"consent": False, "local_user_id": "local_tester"})

    assert handler.session_connected is True
    assert handler.user_id == "local_tester"
    assert ws.messages[-1] == {"type": "session_started", "user_id": "local_tester"}
    await handler.cleanup()


@pytest.mark.asyncio
async def test_start_times_out_when_setup_not_sent(monkeypatch):
    class SilentWebSocket(DummyWebSocket):
        async def receive(self):
            await asyncio.sleep(0.1)
            return {"text": ""}

    monkeypatch.setattr(main.settings, "SETUP_TIMEOUT_SECONDS", 0.01)
    ws = SilentWebSocket()
    handler = main.SessionHandler(ws)

    await handler.start()

    assert ws.messages[0]["code"] == "setup_timeout"
    assert ws.closed_code == 1008
    assert handler.session is None


@pytest.mark.asyncio
async def test_setup_model_error_closes_without_timeout(monkeypatch):
    class UnsupportedModelSession(FakeSession):
        async def connect(self):
            raise GeminiSetupError(
                "gemini_model_unsupported",
                "Configured model is unsupported for Gemini Live.",
            )

    setup_payload = json.dumps(
        {"type": "setup", "consent": False, "local_user_id": "local-user"}
    )
    ws = OneShotWebSocket(setup_payload)
    handler = main.SessionHandler(ws)
    monkeypatch.setattr(main.settings, "AUTH_MODE", "local_dev")
    monkeypatch.setattr(main.settings, "SETUP_TIMEOUT_SECONDS", 0.01)
    monkeypatch.setattr(main, "GeminiLiveSession", UnsupportedModelSession)

    await handler.start()

    error_codes = [msg.get("code") for msg in ws.messages if msg.get("type") == "error"]
    assert "gemini_model_unsupported" in error_codes
    assert "setup_timeout" not in error_codes
    assert ws.closed_code == 1008


@pytest.mark.asyncio
async def test_crisis_degraded_warning_emitted_once(monkeypatch):
    async def _crisis(_text):
        return CrisisAnalysisResult(
            is_crisis=False,
            degraded=True,
            retry_after_seconds=42,
            source="keyword_fallback",
        )

    monkeypatch.setattr(main, "GeminiLiveSession", FakeSession)
    ws = DummyWebSocket()
    handler = main.SessionHandler(ws)
    handler.session = FakeSession()
    handler.session_connected = True
    monkeypatch.setattr(main, "analyze_for_crisis", _crisis)

    await handler.handle_text({"text": "hello"})
    await handler.handle_text({"text": "still here"})

    warnings = [msg for msg in ws.messages if msg.get("type") == "warning"]
    assert len(warnings) == 1
    assert warnings[0]["code"] == "crisis_analysis_degraded"


@pytest.mark.asyncio
async def test_stream_error_on_audio_frame_closes_session(monkeypatch):
    class StreamFailSession(FakeSession):
        async def send_audio(self, _pcm):
            raise GeminiStreamError(
                "gemini_stream_unavailable",
                "Gemini Live stream became unavailable during the session.",
            )

    setup_payload = json.dumps(
        {"type": "setup", "consent": False, "local_user_id": "local-user"}
    )

    class SetupThenAudioWebSocket(DummyWebSocket):
        def __init__(self):
            super().__init__()
            self._messages = [
                {"text": setup_payload},
                {"bytes": b"\x00\x01"},
            ]
            self._idx = 0

        async def receive(self):
            if self._idx >= len(self._messages):
                await asyncio.sleep(0.01)
                raise RuntimeError(
                    'Cannot call "receive" once a disconnect message has been received.'
                )
            msg = self._messages[self._idx]
            self._idx += 1
            return msg

    ws = SetupThenAudioWebSocket()
    handler = main.SessionHandler(ws)
    monkeypatch.setattr(main.settings, "AUTH_MODE", "local_dev")
    monkeypatch.setattr(main, "GeminiLiveSession", StreamFailSession)

    await handler.start()

    error_codes = [msg.get("code") for msg in ws.messages if msg.get("type") == "error"]
    assert "gemini_stream_unavailable" in error_codes
    assert ws.closed_code == 1011


@pytest.mark.asyncio
async def test_image_payload_size_limit(monkeypatch):
    monkeypatch.setattr(main.settings, "MAX_IMAGE_BYTES", 4)
    ws = DummyWebSocket()
    handler = main.SessionHandler(ws)
    handler.session = FakeSession()
    handler.session_connected = True

    oversized_data = base64.b64encode(b"12345").decode()
    await handler.handle_image({"type": "image", "data": oversized_data})

    assert ws.messages[0]["code"] == "payload_too_large"
    assert handler.session.sent_images == []


@pytest.mark.asyncio
async def test_image_pre_decode_size_check(monkeypatch):
    """Pre-decode check should reject oversized base64 strings before allocating memory."""
    monkeypatch.setattr(main.settings, "MAX_IMAGE_BYTES", 4)
    ws = DummyWebSocket()
    handler = main.SessionHandler(ws)
    handler.session = FakeSession()
    handler.session_connected = True

    # 12 bytes decoded -> b64 is 16 chars, threshold = 4*4//3+8 = 13; 16 > 13 triggers pre-check.
    oversized_data = base64.b64encode(b"123456789012").decode()
    assert len(oversized_data) > main.settings.MAX_IMAGE_BYTES * 4 // 3 + 8
    await handler.handle_image({"type": "image", "data": oversized_data})

    assert ws.messages[0]["code"] == "payload_too_large"
    assert handler.session.sent_images == []


@pytest.mark.asyncio
async def test_text_message_length_limit(monkeypatch):
    """Text messages exceeding MAX_TEXT_CHARS are rejected."""
    monkeypatch.setattr(main, "MAX_TEXT_CHARS", 5)
    ws = DummyWebSocket()
    handler = main.SessionHandler(ws)
    handler.session = FakeSession()
    handler.session_connected = True

    async def _crisis(_text):
        return False

    monkeypatch.setattr(main, "analyze_for_crisis", _crisis)

    await handler.handle_text({"text": "123456"})

    assert ws.messages[0]["code"] == "payload_too_large"
    assert handler.session.sent_text == []


@pytest.mark.asyncio
async def test_rate_limit_closes_session_on_spam(monkeypatch):
    """Clients sending more messages than _MSG_RATE_LIMIT within the window are disconnected."""
    import collections

    monkeypatch.setattr(main, "_MSG_RATE_LIMIT", 3)
    monkeypatch.setattr(main, "_MSG_RATE_WINDOW_SECONDS", 60.0)

    ws = DummyWebSocket()
    handler = main.SessionHandler(ws)
    handler.session_connected = True

    async def _crisis(_text):
        return False

    monkeypatch.setattr(main, "GeminiLiveSession", FakeSession)
    monkeypatch.setattr(main, "analyze_for_crisis", _crisis)
    handler.session = FakeSession()

    # Inject 4 timestamps into the deque to simulate being over the limit.
    now = asyncio.get_event_loop().time()
    handler._msg_timestamps = collections.deque([now, now, now, now])

    # One more message should exceed the limit (>3 in window).
    queued = asyncio.Queue()
    await queued.put({"text": json.dumps({"type": "text", "text": "hello"})})

    original_receive = ws.receive

    async def _one_shot():
        return await queued.get()

    ws.receive = _one_shot
    await handler.start()

    error_codes = [m.get("code") for m in ws.messages if m.get("type") == "error"]
    assert "rate_limit_exceeded" in error_codes
    assert ws.closed_code == 1008


@pytest.mark.asyncio
async def test_generate_calm_card_escapes_html_in_fallback(monkeypatch):
    from backend.core import calm_card

    monkeypatch.setattr(calm_card.settings, "CALM_CARD_BACKEND", "local_file")

    def _fail_write(*_args, **_kwargs):
        raise RuntimeError("no local storage in test")

    monkeypatch.setattr(calm_card, "_write_local_calm_card", _fail_write)

    url = await calm_card.generate_calm_card(
        {
            "summary_bullets": ["<script>alert(1)</script>"],
            "calm_plan": ["breathe"],
            "next_action": "<b>drink water</b>",
        },
        "session-x",
    )
    assert url.startswith("data:text/html;base64,")
    html_data = base64.b64decode(url.split(",", 1)[1]).decode()
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_data
    assert "&lt;b&gt;drink water&lt;/b&gt;" in html_data
