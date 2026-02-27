import asyncio
import datetime as dt
import json
import logging
import sqlite3
from pathlib import Path

from backend.core.config import settings

logger = logging.getLogger(__name__)

# Backward-compatible module attributes referenced by older code/tests.
db = None
firestore = None

_firestore_init_attempted = False


def _is_sqlite_backend() -> bool:
    return settings.DATA_BACKEND == "sqlite"


def _sqlite_db_path() -> Path:
    return Path(settings.LOCAL_DB_PATH).expanduser()


def _sqlite_connect() -> sqlite3.Connection:
    db_path = _sqlite_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    return conn


def _initialize_sqlite_schema_sync():
    conn = _sqlite_connect()
    try:
        with conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS user_profiles (
                    user_id TEXT PRIMARY KEY,
                    profile_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """)
    finally:
        conn.close()


async def initialize_data_backend():
    """Initializes storage backend resources required at startup."""
    if _is_sqlite_backend():
        await asyncio.to_thread(_initialize_sqlite_schema_sync)
    else:
        _get_firestore_client()


def _get_firestore_client():
    global db, firestore, _firestore_init_attempted
    if _is_sqlite_backend():
        return None
    if db is not None:
        return db
    if _firestore_init_attempted:
        return None

    _firestore_init_attempted = True
    try:
        from google.cloud import firestore as firestore_module

        firestore = firestore_module
        db = firestore_module.AsyncClient(project=settings.GOOGLE_CLOUD_PROJECT)
    except Exception as exc:
        logger.warning(
            "Could not initialize Firestore client: %s. Data persistence disabled for firestore backend.",
            exc,
        )
        db = None

    return db


def _parse_json_or_empty(value: str) -> dict:
    try:
        parsed = json.loads(value)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def _sqlite_get_user_profile_sync(user_id: str) -> dict:
    conn = _sqlite_connect()
    try:
        cursor = conn.execute(
            "SELECT profile_json FROM user_profiles WHERE user_id = ?",
            (user_id,),
        )
        row = cursor.fetchone()
    finally:
        conn.close()

    if not row:
        return {}
    return _parse_json_or_empty(row["profile_json"])


def _sqlite_update_user_profile_sync(user_id: str, data: dict):
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    payload = json.dumps(data, ensure_ascii=False)
    conn = _sqlite_connect()
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO user_profiles (user_id, profile_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    profile_json=excluded.profile_json,
                    updated_at=excluded.updated_at
                """,
                (user_id, payload, now),
            )
    finally:
        conn.close()


def _sqlite_log_session_sync(session_id: str, user_id: str, summary: str):
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    conn = _sqlite_connect()
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO sessions (session_id, user_id, summary, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    user_id=excluded.user_id,
                    summary=excluded.summary
                """,
                (session_id, user_id, summary, now),
            )
    finally:
        conn.close()


def _sqlite_persist_session_summary_sync(session_id: str, user_id: str, summary_json):
    if isinstance(summary_json, str):
        summary_payload = summary_json
    else:
        summary_payload = json.dumps(summary_json, ensure_ascii=False)

    now = dt.datetime.now(dt.timezone.utc).isoformat()
    conn = _sqlite_connect()
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO sessions (session_id, user_id, summary, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    user_id=excluded.user_id,
                    summary=excluded.summary
                """,
                (session_id, user_id, summary_payload, now),
            )
    finally:
        conn.close()


async def get_user_profile(user_id: str) -> dict:
    if _is_sqlite_backend():
        return await asyncio.to_thread(_sqlite_get_user_profile_sync, user_id)

    firestore_client = _get_firestore_client()
    if not firestore_client:
        return {}
    doc_ref = firestore_client.collection("users").document(user_id)
    doc = await doc_ref.get()
    return doc.to_dict() if doc.exists else {}


async def update_user_profile(user_id: str, data: dict):
    if _is_sqlite_backend():
        await asyncio.to_thread(_sqlite_update_user_profile_sync, user_id, data)
        return

    firestore_client = _get_firestore_client()
    if not firestore_client:
        return
    doc_ref = firestore_client.collection("users").document(user_id)
    await doc_ref.set(data, merge=True)


async def log_session(session_id: str, user_id: str, summary: str = ""):
    if _is_sqlite_backend():
        await asyncio.to_thread(_sqlite_log_session_sync, session_id, user_id, summary)
        return

    firestore_client = _get_firestore_client()
    if not firestore_client:
        return
    doc_ref = firestore_client.collection("sessions").document(session_id)
    await doc_ref.set(
        {"userId": user_id, "summary": summary, "timestamp": firestore.SERVER_TIMESTAMP}
    )


async def persist_session_summary(session_id: str, user_id: str, summary_json):
    if _is_sqlite_backend():
        await asyncio.to_thread(
            _sqlite_persist_session_summary_sync, session_id, user_id, summary_json
        )
        return

    firestore_client = _get_firestore_client()
    if not firestore_client:
        return
    doc_ref = firestore_client.collection("sessions").document(session_id)
    if isinstance(summary_json, str):
        summary_payload = summary_json
    else:
        summary_payload = json.dumps(summary_json, ensure_ascii=False)
    await doc_ref.set(
        {
            "userId": user_id,
            "summary": summary_payload,
            "timestamp": firestore.SERVER_TIMESTAMP,
        },
        merge=True,
    )
