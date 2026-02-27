import asyncio
import logging
from typing import Any

from backend.core.config import settings

logger = logging.getLogger(__name__)

_firebase_auth = None
_firebase_init_failed = False


def _init_firebase_auth():
    global _firebase_auth, _firebase_init_failed
    if _firebase_auth is not None or _firebase_init_failed:
        return _firebase_auth

    try:
        import firebase_admin
        from firebase_admin import auth as firebase_auth

        try:
            firebase_admin.get_app()
        except ValueError:
            firebase_admin.initialize_app()

        _firebase_auth = firebase_auth
    except Exception as exc:
        _firebase_init_failed = True
        logger.warning("Failed to initialize Firebase auth client: %s", exc)

    return _firebase_auth


def _resolve_local_user_id(local_user_id: str | None) -> str:
    if isinstance(local_user_id, str):
        candidate = local_user_id.strip()
        if candidate:
            return candidate[:128]
    return settings.LOCAL_USER_ID_DEFAULT


async def verify_token_async(
    id_token: str | None, local_user_id: str | None = None
) -> dict[str, Any] | None:
    """Verifies Firebase tokens in cloud mode or returns local principal in local mode."""
    if settings.AUTH_MODE == "local_dev":
        return {"uid": _resolve_local_user_id(local_user_id)}

    auth_client = _init_firebase_auth()
    if auth_client is None:
        return None
    if not isinstance(id_token, str) or not id_token.strip():
        return None

    try:
        decoded_token = await asyncio.to_thread(auth_client.verify_id_token, id_token)
        return decoded_token
    except Exception as exc:
        logger.warning("Failed to verify Firebase token: %s", exc)
        return None
