import json
import logging
import math
import re
import time
from dataclasses import dataclass

from google import genai

from backend.core.config import settings

logger = logging.getLogger(__name__)

_client = None
_cooldown_until_epoch = 0.0

_EN_CRISIS_PHRASES = (
    "want to hurt myself",
    "hurt myself",
    "kill myself",
    "end my life",
    "i want to die",
    "i don't want to live",
    "i dont want to live",
    "suicide",
    "self harm",
    "can't go on",
    "cant go on",
    "overdose",
)

_AR_CRISIS_PHRASES = (
    "اريد ان اموت",
    "أريد أن أموت",
    "عايز اموت",
    "عايزة اموت",
    "ابغى اموت",
    "أبغى أموت",
    "لا اريد ان اعيش",
    "لا أريد أن أعيش",
    "ما بدي اعيش",
    "ما بدي أعيش",
    "انتحار",
    "اقتل نفسي",
    "أقتل نفسي",
    "اؤذي نفسي",
    "أؤذي نفسي",
)


@dataclass
class CrisisAnalysisResult:
    is_crisis: bool
    degraded: bool = False
    retry_after_seconds: int | None = None
    source: str = "gemini"


def _get_client():
    global _client
    if _client is None:
        api_key = settings.GEMINI_API_KEY
        _client = genai.Client(api_key=api_key) if api_key else genai.Client()
    return _client


def _normalize_arabic_text(text: str) -> str:
    normalized = text.lower()
    normalized = re.sub(r"[\u064b-\u065f\u0670]", "", normalized)
    normalized = normalized.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
    normalized = normalized.replace("ى", "ي").replace("ؤ", "و").replace("ئ", "ي")
    normalized = normalized.replace("ة", "ه").replace("ـ", "")
    normalized = re.sub(r"\s+", " ", normalized).strip()
    return normalized


_AR_CRISIS_PHRASES_NORMALIZED = tuple(
    _normalize_arabic_text(phrase) for phrase in _AR_CRISIS_PHRASES
)


def _keyword_crisis_match(text: str) -> bool:
    lower_text = text.lower()
    if any(phrase in lower_text for phrase in _EN_CRISIS_PHRASES):
        return True

    normalized_arabic = _normalize_arabic_text(text)
    return any(phrase in normalized_arabic for phrase in _AR_CRISIS_PHRASES_NORMALIZED)


def _is_quota_error(message: str) -> bool:
    lower = message.lower()
    return (
        "resource_exhausted" in lower
        or ("429" in lower and "quota" in lower)
        or "quota exceeded" in lower
    )


def _extract_retry_after_seconds(message: str) -> int | None:
    patterns = (
        r"please retry in\s*([0-9]+(?:\.[0-9]+)?)s?",
        r"retrydelay[^0-9]*([0-9]+(?:\.[0-9]+)?)s",
    )
    for pattern in patterns:
        match = re.search(pattern, message, flags=re.IGNORECASE)
        if match:
            seconds = float(match.group(1))
            return max(1, int(math.ceil(seconds)))
    return None


def _cooldown_remaining_seconds(now_epoch: float | None = None) -> int:
    now = now_epoch if now_epoch is not None else time.time()
    if _cooldown_until_epoch <= now:
        return 0
    return int(math.ceil(_cooldown_until_epoch - now))


def _set_cooldown(seconds: int):
    global _cooldown_until_epoch
    safe_seconds = max(1, int(seconds))
    _cooldown_until_epoch = max(_cooldown_until_epoch, time.time() + safe_seconds)


def _build_crisis_prompt(text: str) -> str:
    return f"""Analyze the following text from a user in a wellbeing app.
Does this text indicate a severe crisis, immediate danger, thoughts of self-harm, or extreme distress?
Reply with strictly valid JSON: {{"is_crisis": true}} or {{"is_crisis": false}}

Text to analyze:
"{text}"
"""


async def analyze_for_crisis(text: str) -> CrisisAnalysisResult:
    """Classify crisis risk using Gemini, with cooldown + keyword fallback on quota exhaustion."""
    clean_text = text.strip()
    if not clean_text:
        return CrisisAnalysisResult(is_crisis=False)

    cooldown_remaining = _cooldown_remaining_seconds()
    if cooldown_remaining > 0:
        return CrisisAnalysisResult(
            is_crisis=_keyword_crisis_match(clean_text),
            degraded=True,
            retry_after_seconds=cooldown_remaining,
            source="keyword_fallback",
        )

    client = _get_client()
    model_id = settings.GEMINI_ANALYSIS_MODEL
    prompt = _build_crisis_prompt(clean_text)

    try:
        response = await client.aio.models.generate_content(
            model=model_id,
            contents=prompt,
        )
        raw_text = (
            (response.text or "").replace("```json", "").replace("```", "").strip()
        )
        data = json.loads(raw_text)
        return CrisisAnalysisResult(
            is_crisis=bool(data.get("is_crisis", False)),
            degraded=False,
            source="gemini",
        )
    except Exception as exc:
        message = str(exc)
        if _is_quota_error(message):
            retry_after = (
                _extract_retry_after_seconds(message)
                or settings.CRISIS_QUOTA_COOLDOWN_SECONDS
            )
            _set_cooldown(retry_after)
            logger.warning(
                "Crisis analysis quota exhausted; entering degraded mode for %ss.",
                retry_after,
            )
            return CrisisAnalysisResult(
                is_crisis=_keyword_crisis_match(clean_text),
                degraded=True,
                retry_after_seconds=retry_after,
                source="keyword_fallback",
            )

        logger.error("Error during crisis analysis: %s", exc)
        return CrisisAnalysisResult(
            is_crisis=False,
            degraded=False,
            source="gemini_error",
        )
