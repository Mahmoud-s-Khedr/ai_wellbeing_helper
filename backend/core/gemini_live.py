import contextlib
import asyncio
import logging

from google import genai
from google.genai import types
from websockets.exceptions import ConnectionClosed

from backend.core.config import settings

logger = logging.getLogger(__name__)


class GeminiSetupError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class GeminiStreamError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class GeminiLiveSession:
    def __init__(self):
        self.api_key = settings.GEMINI_API_KEY
        self.client = (
            genai.Client(api_key=self.api_key) if self.api_key else genai.Client()
        )
        self.model_id = settings.GEMINI_LIVE_MODEL
        self.session = None
        self.config = types.LiveConnectConfig(
            response_modalities=[types.Modality.AUDIO],
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name="Aoede")
                )
            ),
        )
        self._receive_task = None
        self.audio_queue = asyncio.Queue()
        self.text_queue = asyncio.Queue()
        self.collected_text = []
        self.exit_stack = contextlib.AsyncExitStack()
        self._reconnect_lock = asyncio.Lock()
        self._closed = False

    async def connect(self):
        """Establish the Live connect session."""
        self._closed = False
        logger.info(f"Connecting to Gemini Live API ({self.model_id})...")
        await self._open_connection(classify_setup_errors=True)
        logger.info("Connected to Gemini Live API.")

    def _build_live_connect_context(self):
        """Supports both current and legacy google-genai live connection shapes."""
        aio = self.client.aio

        live_client = getattr(aio, "live", None)
        if live_client and hasattr(live_client, "connect"):
            return live_client.connect(model=self.model_id, config=self.config)

        models_client = getattr(aio, "models", None)
        if models_client and hasattr(models_client, "live_connect"):
            return models_client.live_connect(model=self.model_id, config=self.config)

        raise GeminiSetupError(
            "gemini_live_api_unavailable",
            "Gemini Live API client shape is unavailable in this environment. "
            "Expected either `client.aio.live.connect` or "
            "`client.aio.models.live_connect`.",
        )

    def _classify_setup_error(self, exc: Exception) -> GeminiSetupError:
        message = str(exc)
        lower = message.lower()
        if (
            "not supported for bidigeneratecontent" in lower
            or "is not found for api version" in lower
            or "call listmode" in lower
            or "model" in lower
            and "not found" in lower
        ):
            return GeminiSetupError(
                "gemini_model_unsupported",
                (
                    f"Configured model '{self.model_id}' is unsupported for Gemini "
                    "Live bidirectional generation. Set "
                    "GEMINI_LIVE_MODEL=models/gemini-2.5-flash-native-audio-preview-12-2025 "
                    "and restart the backend."
                ),
            )
        return GeminiSetupError(
            "gemini_setup_failed",
            f"Failed to initialize Gemini Live session: {message}",
        )

    def _is_recoverable_stream_error(self, exc: Exception) -> bool:
        if isinstance(exc, (ConnectionClosed, TimeoutError)):
            return True
        lower = str(exc).lower()
        markers = (
            "connection closed",
            "no close frame received",
            "keepalive ping timeout",
            "timed out while closing connection",
            "cannot call write() after write_eof()",
        )
        return any(marker in lower for marker in markers)

    async def _open_connection(self, *, classify_setup_errors: bool):
        connect_ctx = self._build_live_connect_context()
        try:
            self.session = await self.exit_stack.enter_async_context(connect_ctx)
        except GeminiSetupError as exc:
            if classify_setup_errors:
                raise
            raise GeminiStreamError(
                "gemini_stream_unavailable",
                f"Failed to reconnect Gemini Live session: {exc}",
            ) from exc
        except Exception as exc:
            if classify_setup_errors:
                raise self._classify_setup_error(exc) from exc
            raise GeminiStreamError(
                "gemini_stream_unavailable",
                f"Failed to reconnect Gemini Live session: {exc}",
            ) from exc

        # Keep a single active receive task tied to the latest live session.
        if self._receive_task:
            self._receive_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._receive_task
        self._receive_task = asyncio.create_task(self._receive_loop())

    async def _reset_connection(self):
        if self._receive_task:
            self._receive_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._receive_task
            self._receive_task = None

        try:
            await self.exit_stack.aclose()
        except Exception as close_exc:
            logger.warning(
                "Error while closing Gemini Live session context: %s", close_exc
            )

        self.exit_stack = contextlib.AsyncExitStack()
        self.session = None

    async def _reconnect(self):
        async with self._reconnect_lock:
            if self._closed:
                raise GeminiStreamError(
                    "gemini_stream_unavailable",
                    "Gemini Live session is already closed.",
                )

            attempts = max(1, settings.GEMINI_LIVE_RECONNECT_ATTEMPTS)
            backoff_ms = max(0, settings.GEMINI_LIVE_RECONNECT_BACKOFF_MS)
            last_error = None

            for attempt in range(1, attempts + 1):
                try:
                    logger.warning(
                        "Reconnecting Gemini Live session (attempt %s/%s)...",
                        attempt,
                        attempts,
                    )
                    await self._reset_connection()
                    await self._open_connection(classify_setup_errors=False)
                    logger.info("Gemini Live session reconnected.")
                    return
                except GeminiStreamError as exc:
                    last_error = exc
                except Exception as exc:
                    last_error = GeminiStreamError(
                        "gemini_stream_unavailable",
                        f"Unexpected reconnect failure: {exc}",
                    )

                if attempt < attempts and backoff_ms > 0:
                    await asyncio.sleep((backoff_ms / 1000.0) * attempt)

            if last_error:
                raise last_error
            raise GeminiStreamError(
                "gemini_stream_unavailable",
                "Gemini Live stream is unavailable after reconnect attempts.",
            )

    async def _send_with_reconnect(self, **kwargs):
        if self._closed:
            raise GeminiStreamError(
                "gemini_stream_unavailable",
                "Gemini Live session is closed.",
            )

        send_attempts = max(1, settings.GEMINI_LIVE_RECONNECT_ATTEMPTS + 1)
        last_exc = None

        for attempt in range(1, send_attempts + 1):
            if not self.session:
                await self._reconnect()

            try:
                await self.session.send(**kwargs)
                return
            except Exception as exc:
                if not self._is_recoverable_stream_error(exc):
                    raise GeminiStreamError(
                        "gemini_stream_unavailable",
                        f"Gemini Live stream send failed: {exc}",
                    ) from exc

                last_exc = exc
                if attempt >= send_attempts:
                    break
                logger.warning(
                    "Gemini Live send failed (%s/%s): %s",
                    attempt,
                    send_attempts,
                    exc,
                )
                await self._reconnect()

        raise GeminiStreamError(
            "gemini_stream_unavailable",
            "Gemini Live stream became unavailable during the session. "
            "Please reconnect.",
        ) from last_exc

    async def close(self):
        """Close the session."""
        self._closed = True
        await self._reset_connection()
        logger.info("Gemini Live session closed.")

    async def send_audio(self, pcm_chunk: bytes):
        """Send a 16kHz PCM chunk to Gemini."""
        await self._send_with_reconnect(
            input={"data": pcm_chunk, "mime_type": "audio/pcm;rate=16000"}
        )

    async def send_text(self, text: str, end_of_turn: bool = True):
        """Send a text message to Gemini."""
        await self._send_with_reconnect(input=text, end_of_turn=end_of_turn)

    async def send_image(self, frame_bytes: bytes, mime_type: str = "image/jpeg"):
        """Send a camera frame (JPEG) to Gemini for vision context."""
        await self._send_with_reconnect(
            input={"data": frame_bytes, "mime_type": mime_type}
        )

    async def send_end_of_turn(self):
        """Signal that the user has finished speaking."""
        await self._send_with_reconnect(end_of_turn=True)

    async def _receive_loop(self):
        """Continuously receive from Gemini and place audio/text into queues."""
        try:
            async for response in self.session.receive():
                if response.server_content:
                    if response.server_content.model_turn:
                        for part in response.server_content.model_turn.parts:
                            if part.inline_data:
                                # 24kHz PCM audio from Gemini
                                await self.audio_queue.put(part.inline_data.data)
                            elif part.text:
                                self.collected_text.append(part.text)
                                # Forward text to client
                                await self.text_queue.put(
                                    {"type": "text", "text": part.text}
                                )
                    if response.server_content.turn_complete:
                        await self.text_queue.put({"type": "turn_complete"})

        except asyncio.CancelledError:
            pass
        except Exception as e:
            if self._is_recoverable_stream_error(e):
                logger.warning("Gemini receive loop ended due to stream closure: %s", e)
            else:
                logger.error(f"Error in Gemini receive loop: {e}")

    async def get_next_audio_chunk(self):
        """Get the next 24kHz PCM audio chunk from Gemini."""
        return await self.audio_queue.get()
