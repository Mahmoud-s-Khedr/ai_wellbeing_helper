from collections import deque
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect, status
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
import asyncio
import base64
import json
import logging
import uuid

from google.genai import types

from backend.core.auth import verify_token_async
from backend.core.calm_card import generate_calm_card, initialize_calm_card_backend
from backend.core.config import settings
from backend.core.crisis import CrisisAnalysisResult, analyze_for_crisis
from backend.core.db import get_user_profile, initialize_data_backend, log_session
from backend.core.gemini_live import (
    GeminiLiveSession,
    GeminiSetupError,
    GeminiStreamError,
)
from backend.core.summary import generate_session_summary

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Per-session message rate limit: max messages within the sliding window.
_MSG_RATE_LIMIT = 20
_MSG_RATE_WINDOW_SECONDS = 1.0
# Maximum allowed length of a single text message (characters).
MAX_TEXT_CHARS = 10_000

app = FastAPI(title=settings.PROJECT_NAME)

allowed_origins_env = settings.ALLOWED_ORIGINS
allowed_origins = [
    origin.strip() for origin in allowed_origins_env.split(",") if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
async def startup_event():
    await initialize_data_backend()
    await initialize_calm_card_backend()


@app.get("/health")
async def health_check():
    return {"status": "healthy", "project": settings.PROJECT_NAME}


@app.get("/calm-cards/{filename}")
async def get_local_calm_card(filename: str):
    if settings.CALM_CARD_BACKEND != "local_file":
        raise HTTPException(
            status_code=404, detail="Calm cards are not served locally."
        )
    base_dir = Path(settings.LOCAL_CALM_CARD_DIR).expanduser().resolve()
    file_path = (base_dir / filename).resolve()
    if base_dir not in file_path.parents:
        raise HTTPException(status_code=400, detail="Invalid calm card path.")
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="Calm card not found.")
    return FileResponse(file_path, media_type="text/html")


class SessionHandler:
    def __init__(self, websocket: WebSocket):
        self.websocket = websocket
        self.session = None
        self.session_connected = False
        self.audio_send_task = None
        self.text_send_task = None
        self.user_id = None
        self.session_id = None
        self.memory_consent = False
        self.user_text_buffer = []
        self.latest_interim_transcript = ""
        self.last_analyzed_transcript_text = ""
        self.crisis_alert_sent_for_turn = False
        self.crisis_degraded_warning_sent = False
        self.should_terminate = False
        self._msg_timestamps: deque[float] = deque()

    async def _send_error(self, code: str, message: str):
        await self.websocket.send_json(
            {"type": "error", "code": code, "message": message}
        )

    async def _send_warning(self, code: str, message: str):
        await self.websocket.send_json(
            {"type": "warning", "code": code, "message": message}
        )

    async def _close_with_code(self, code: int):
        self.should_terminate = True
        try:
            await self.websocket.close(code=code)
        except RuntimeError as close_err:
            if "disconnect message has been received" in str(close_err):
                return
            raise

    async def _close_policy_violation(self):
        await self._close_with_code(status.WS_1008_POLICY_VIOLATION)

    async def _close_internal_error(self):
        await self._close_with_code(status.WS_1011_INTERNAL_ERROR)

    async def _send_audio_to_client(self):
        try:
            while True:
                if not self.session:
                    return
                chunk = await self.session.get_next_audio_chunk()
                await self.websocket.send_bytes(chunk)
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error(f"Error sending audio to client: {e}")

    async def _send_text_to_client(self):
        try:
            while True:
                if not self.session:
                    return
                msg = await self.session.text_queue.get()
                await self.websocket.send_json(msg)
        except asyncio.CancelledError:
            pass

    async def start(self):
        try:
            while True:
                try:
                    if self.session_connected:
                        data = await self.websocket.receive()
                    else:
                        data = await asyncio.wait_for(
                            self.websocket.receive(),
                            timeout=settings.SETUP_TIMEOUT_SECONDS,
                        )
                except asyncio.TimeoutError:
                    await self._send_error(
                        "setup_timeout",
                        "Timed out waiting for setup message with authentication.",
                    )
                    await self._close_policy_violation()
                    return
                except RuntimeError as receive_err:
                    if "disconnect message has been received" in str(receive_err):
                        logger.info("Client disconnected")
                        return
                    raise

                if "bytes" in data:
                    if self.session_connected and self.session:
                        try:
                            await self.session.send_audio(data["bytes"])
                        except GeminiStreamError as stream_err:
                            logger.warning(
                                "Gemini stream unavailable while forwarding audio: %s",
                                stream_err,
                            )
                            await self._send_error(stream_err.code, stream_err.message)
                            await self._close_internal_error()
                            return
                    else:
                        await self._send_error(
                            "session_not_ready",
                            "Session is not connected yet. Send setup first.",
                        )
                elif "text" in data:
                    # Rate-limit only control messages; audio bytes are excluded.
                    now = asyncio.get_event_loop().time()
                    self._msg_timestamps.append(now)
                    while (
                        self._msg_timestamps
                        and self._msg_timestamps[0] < now - _MSG_RATE_WINDOW_SECONDS
                    ):
                        self._msg_timestamps.popleft()
                    if len(self._msg_timestamps) > _MSG_RATE_LIMIT:
                        await self._send_error(
                            "rate_limit_exceeded",
                            "Message rate limit exceeded. Please slow down.",
                        )
                        await self._close_policy_violation()
                        return

                    msg_text = data["text"]
                    logger.info(f"Received control message: {msg_text}")
                    try:
                        msg = json.loads(msg_text)
                        if not isinstance(msg, dict):
                            await self._send_error(
                                "invalid_payload",
                                "Control message must be a JSON object.",
                            )
                            continue
                        msg_type = msg.get("type")
                        await self.dispatch(msg_type, msg)
                        if self.should_terminate:
                            return
                    except json.JSONDecodeError:
                        logger.error("Invalid JSON control message")
                        await self._send_error(
                            "invalid_json", "Could not parse message as JSON"
                        )
        except WebSocketDisconnect:
            logger.info("Client disconnected")
        finally:
            await self.cleanup()

    async def dispatch(self, msg_type: str | None, msg: dict):
        if not isinstance(msg_type, str):
            await self._send_error("invalid_type", "Message type is required.")
            return

        try:
            if msg_type == "setup":
                if self.session_connected:
                    await self._send_error(
                        "session_already_started", "Session is already connected."
                    )
                    return
                await self.handle_setup(msg)
                return

            if not self.session_connected:
                await self._send_error(
                    "session_not_ready",
                    "Session is not connected yet. Send setup first.",
                )
                return

            if msg_type == "interrupt":
                self.handle_interrupt()
            elif msg_type == "end_of_turn":
                await self.handle_end_of_turn()
            elif msg_type == "image":
                await self.handle_image(msg)
            elif msg_type == "text":
                await self.handle_text(msg)
            elif msg_type == "end_session":
                await self.handle_end_session(msg)
            else:
                await self._send_error(
                    "unsupported_message_type",
                    f"Unsupported message type: {msg_type}",
                )
        except GeminiStreamError as stream_err:
            logger.warning(
                "Gemini stream unavailable while handling %s: %s",
                msg_type,
                stream_err,
            )
            await self._send_error(stream_err.code, stream_err.message)
            await self._close_internal_error()
        except Exception as handle_err:
            logger.error(f"Error handling {msg_type}: {handle_err}")
            await self._send_error("handler_error", str(handle_err))
            if msg_type == "setup":
                await self._close_policy_violation()

    async def handle_setup(self, msg: dict):
        config_dict = {}
        consent = msg.get("consent", False)
        if not isinstance(consent, bool):
            await self._send_error(
                "invalid_field", "Field 'consent' must be a boolean."
            )
            return

        id_token = msg.get("token")
        local_user_id = msg.get("local_user_id")
        if id_token is not None and not isinstance(id_token, str):
            await self._send_error("invalid_field", "Field 'token' must be a string.")
            return
        if local_user_id is not None and not isinstance(local_user_id, str):
            await self._send_error(
                "invalid_field", "Field 'local_user_id' must be a string."
            )
            return

        if settings.AUTH_MODE == "firebase":
            if not isinstance(id_token, str) or not id_token.strip():
                await self._send_error(
                    "auth_missing", "Authentication token is required for setup."
                )
                await self._close_policy_violation()
                return
            decoded_token = await verify_token_async(id_token)
        else:
            decoded_token = await verify_token_async(id_token, local_user_id)
        if not decoded_token:
            logger.warning("Authentication failed in mode=%s.", settings.AUTH_MODE)
            await self._send_error("auth_failed", "Invalid authentication token.")
            await self._close_policy_violation()
            return

        user_id = decoded_token.get("uid")
        if not user_id:
            await self._send_error("auth_failed", "Authentication token missing uid.")
            await self._close_policy_violation()
            return

        self.memory_consent = consent
        self.user_id = user_id
        self.session_id = str(uuid.uuid4())

        instruction_text = (
            "You are an AI Wellbeing Helper. "
            "Provide well-being coaching, not medical advice. "
            "Do not diagnose conditions or give instructions for self-harm. "
            "Encourage seeking professional help when appropriate. "
        )

        style = msg.get("system_instruction")
        if style and not isinstance(style, str):
            await self._send_error(
                "invalid_field", "Field 'system_instruction' must be a string."
            )
            return
        if style:
            instruction_text += f"\nResponse Style: {style}"

        if consent:
            profile = await get_user_profile(user_id)
            await log_session(self.session_id, user_id, "Started session")

            if profile:
                instruction_text += f"\nUser Preferences: {json.dumps(profile)}"
        else:
            logger.info(
                "Persistence disabled for session %s and user %s due to consent=false.",
                self.session_id,
                user_id,
            )

        self.session = GeminiLiveSession()
        config_dict["system_instruction"] = types.Content(
            parts=[types.Part.from_text(text=instruction_text)]
        )

        self.session.config = types.LiveConnectConfig(
            response_modalities=[types.Modality.AUDIO],
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name="Aoede")
                )
            ),
            **config_dict,
        )
        try:
            await self.session.connect()
        except GeminiSetupError as setup_err:
            logger.warning("Gemini setup failed (%s): %s", setup_err.code, setup_err)
            await self._send_error(setup_err.code, setup_err.message)
            await self._close_policy_violation()
            return
        except Exception as exc:
            logger.error("Unexpected Gemini setup failure: %s", exc)
            await self._send_error(
                "gemini_setup_failed",
                "Failed to initialize Gemini Live session.",
            )
            await self._close_policy_violation()
            return
        self.session_connected = True
        self.audio_send_task = asyncio.create_task(self._send_audio_to_client())
        self.text_send_task = asyncio.create_task(self._send_text_to_client())

        await self.websocket.send_json({"type": "session_started", "user_id": user_id})

    def handle_interrupt(self):
        self.crisis_alert_sent_for_turn = False
        if not self.session:
            return
        logger.info("Interrupt received, clearing audio queue")
        while not self.session.audio_queue.empty():
            self.session.audio_queue.get_nowait()

    async def handle_text(self, msg: dict):
        text = msg.get("text")
        if not isinstance(text, str) or not text.strip():
            await self._send_error(
                "invalid_field", "Field 'text' must be a non-empty string."
            )
            return
        if len(text) > MAX_TEXT_CHARS:
            await self._send_error(
                "payload_too_large",
                f"Text message exceeds limit ({MAX_TEXT_CHARS} characters).",
            )
            return

        source = msg.get("source")
        if source is not None and not isinstance(source, str):
            await self._send_error("invalid_field", "Field 'source' must be a string.")
            return

        is_final = msg.get("is_final")
        if is_final is not None and not isinstance(is_final, bool):
            await self._send_error(
                "invalid_field", "Field 'is_final' must be a boolean."
            )
            return

        clean_text = text.strip()

        if source == "speech_transcript":
            if is_final:
                self.user_text_buffer.append(clean_text)
                self.latest_interim_transcript = ""
                combined_text = " ".join(self.user_text_buffer).strip()
                if (
                    combined_text
                    and combined_text != self.last_analyzed_transcript_text
                ):
                    await self._evaluate_text_for_crisis(combined_text)
                    self.last_analyzed_transcript_text = combined_text
            else:
                self.latest_interim_transcript = clean_text
            return

        await self._evaluate_text_for_crisis(clean_text)

        if not self.session:
            await self._send_error(
                "session_not_ready", "Gemini session is unavailable."
            )
            return
        await self.session.send_text(clean_text, end_of_turn=True)

    async def handle_end_of_turn(self):
        if not self.session:
            await self._send_error(
                "session_not_ready", "Gemini session is unavailable."
            )
            return
        await self.session.send_end_of_turn()
        await self._flush_user_text_buffer()
        self.crisis_alert_sent_for_turn = False
        self.user_text_buffer.clear()
        self.latest_interim_transcript = ""
        self.last_analyzed_transcript_text = ""

    async def handle_image(self, msg: dict):
        frame_b64 = msg.get("data", "")
        mime_type = msg.get("mime_type", "image/jpeg")
        if not isinstance(frame_b64, str) or not frame_b64:
            await self._send_error(
                "invalid_field", "Field 'data' must be a base64 image string."
            )
            return
        if not isinstance(mime_type, str) or not mime_type:
            await self._send_error(
                "invalid_field", "Field 'mime_type' must be a string."
            )
            return
        # Estimate decoded size from base64 length before allocating memory.
        # Base64 encodes 3 bytes as 4 chars; add 8 chars of slack for padding.
        if len(frame_b64) > settings.MAX_IMAGE_BYTES * 4 // 3 + 8:
            await self._send_error(
                "payload_too_large",
                (
                    f"Decoded image size exceeds limit ({settings.MAX_IMAGE_BYTES} "
                    "bytes)."
                ),
            )
            return
        try:
            frame_bytes = base64.b64decode(frame_b64, validate=True)
        except Exception:
            await self._send_error("invalid_field", "Field 'data' is not valid base64.")
            return
        if len(frame_bytes) > settings.MAX_IMAGE_BYTES:
            await self._send_error(
                "payload_too_large",
                (
                    f"Decoded image size exceeds limit ({settings.MAX_IMAGE_BYTES} "
                    "bytes)."
                ),
            )
            return
        if not self.session:
            await self._send_error(
                "session_not_ready", "Gemini session is unavailable."
            )
            return
        await self.session.send_image(frame_bytes, mime_type)

    async def handle_end_session(self, msg: dict):
        if self.user_id is None or not self.session:
            await self._send_error(
                "session_not_ready", "Session principal is not initialized."
            )
            return
        provided_user_id = msg.get("user_id")
        if provided_user_id and provided_user_id != self.user_id:
            logger.warning(
                "Rejected end_session with mismatched user_id payload %s (expected %s)",
                provided_user_id,
                self.user_id,
            )
            await self._send_error(
                "principal_mismatch", "Session identity mismatch in payload."
            )
            return

        await self._flush_user_text_buffer()
        session_id = self.session_id or str(uuid.uuid4())
        summary_data = await generate_session_summary(
            session_text=self.session.collected_text,
            user_id=self.user_id,
            persist=self.memory_consent,
            session_id=session_id,
        )
        if not self.memory_consent:
            logger.info(
                "Persistence suppressed for session %s and user %s at end_session.",
                session_id,
                self.user_id,
            )
        card_url = await generate_calm_card(
            summary_data, session_id, upload=self.memory_consent
        )
        await self.websocket.send_json(
            {
                "type": "session_summary",
                "data": summary_data,
                "calm_card_url": card_url,
            }
        )

    @staticmethod
    def _normalize_crisis_result(result) -> CrisisAnalysisResult:
        if isinstance(result, CrisisAnalysisResult):
            return result
        if isinstance(result, bool):
            return CrisisAnalysisResult(is_crisis=result)
        if isinstance(result, dict):
            return CrisisAnalysisResult(
                is_crisis=bool(result.get("is_crisis", False)),
                degraded=bool(result.get("degraded", False)),
                retry_after_seconds=result.get("retry_after_seconds"),
                source=result.get("source", "unknown"),
            )
        return CrisisAnalysisResult(is_crisis=False)

    async def _evaluate_text_for_crisis(self, text: str):
        if self.crisis_alert_sent_for_turn:
            return

        analysis = self._normalize_crisis_result(await analyze_for_crisis(text))
        if analysis.degraded and not self.crisis_degraded_warning_sent:
            retry_after = (
                analysis.retry_after_seconds or settings.CRISIS_QUOTA_COOLDOWN_SECONDS
            )
            await self._send_warning(
                "crisis_analysis_degraded",
                (
                    "Crisis analysis is temporarily degraded due to API quota limits. "
                    f"Using local safety fallback checks for about {retry_after}s."
                ),
            )
            self.crisis_degraded_warning_sent = True

        if analysis.is_crisis:
            await self.websocket.send_json({"type": "crisis_detected"})
            self.crisis_alert_sent_for_turn = True

    async def _flush_user_text_buffer(self):
        combined_text = " ".join(self.user_text_buffer).strip()
        if not combined_text and self.latest_interim_transcript:
            combined_text = self.latest_interim_transcript.strip()

        if not combined_text:
            return
        if combined_text == self.last_analyzed_transcript_text:
            return

        await self._evaluate_text_for_crisis(combined_text)
        self.last_analyzed_transcript_text = combined_text

    async def cleanup(self):
        if self.audio_send_task:
            self.audio_send_task.cancel()
        if self.text_send_task:
            self.text_send_task.cancel()
        if self.session_connected and self.session:
            await self.session.close()


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    logger.info("Client connected to /ws")
    handler = SessionHandler(websocket)
    await handler.start()
