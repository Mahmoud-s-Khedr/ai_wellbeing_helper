import json
import re
import logging
import uuid
from google import genai

from backend.core.config import settings
from backend.core.db import persist_session_summary

logger = logging.getLogger(__name__)

_client = None


def _get_client():
    global _client
    if _client is None:
        api_key = settings.GEMINI_API_KEY
        _client = genai.Client(api_key=api_key) if api_key else genai.Client()
    return _client


async def _persist_summary_to_firestore(user_id: str, data: dict):
    # Kept for backward compatibility; delegates to shared persistence backend.
    await persist_session_summary(str(uuid.uuid4()), user_id, data)


async def generate_session_summary(
    session_text: list,
    user_id: str = "anonymous",
    persist: bool = False,
    session_id: str | None = None,
) -> dict:
    """
    Takes the collected model response text from a session and generates:
    - 5-bullet summary
    - 3-step calm plan
    - next_action
    """
    client = _get_client()
    model_id = settings.GEMINI_ANALYSIS_MODEL

    transcript = "\n".join(session_text) if session_text else "No transcript available."

    prompt = f"""You are summarizing a wellbeing coaching session. Based on the session content below, generate a JSON object with the following fields:
- "summary_bullets": array of 5 bullet point strings summarizing the session
- "calm_plan": array of 3 short action steps for the user to feel calmer
- "next_action": a single string: one small, actionable thing the user can do in the next 10 minutes

Return ONLY valid JSON, no markdown, no explanation.

Session transcript:
{transcript}
"""

    try:
        response = await client.aio.models.generate_content(
            model=model_id, contents=prompt
        )
        text = response.text.strip()
        # Strip any markdown code fence if present
        text = re.sub(r"^```json\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
        data = json.loads(text)

        # Validate expected keys and supply defaults for any that are missing or wrong type.
        if not isinstance(data.get("summary_bullets"), list):
            logger.warning("summary_bullets missing or wrong type in AI response; using default.")
            data["summary_bullets"] = ["Session ended."]
        if not isinstance(data.get("calm_plan"), list):
            logger.warning("calm_plan missing or wrong type in AI response; using default.")
            data["calm_plan"] = ["Take a deep breath.", "Drink some water.", "Rest for a moment."]
        if not isinstance(data.get("next_action"), str):
            logger.warning("next_action missing or wrong type in AI response; using default.")
            data["next_action"] = "Take a short 5-minute walk."

        if persist:
            try:
                persist_id = session_id or str(uuid.uuid4())
                await persist_session_summary(persist_id, user_id, data)
            except Exception as db_err:
                logger.warning(f"Could not store session summary: {db_err}")

        return data

    except Exception as e:
        logger.error(f"Error generating session summary: {e}")
        return {
            "summary_bullets": ["Session ended."],
            "calm_plan": [
                "Take a deep breath.",
                "Drink some water.",
                "Rest for a moment.",
            ],
            "next_action": "Take a short 5-minute walk.",
        }
