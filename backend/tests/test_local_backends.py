import asyncio
import base64
import sqlite3

from fastapi.testclient import TestClient

from backend import main
from backend.core import calm_card, db


async def _setup_sqlite(monkeypatch, tmp_path):
    monkeypatch.setattr(db.settings, "DATA_BACKEND", "sqlite")
    monkeypatch.setattr(db.settings, "LOCAL_DB_PATH", str(tmp_path / "local.db"))
    await db.initialize_data_backend()


def _query_sqlite_row(db_path, query, params=()):
    conn = sqlite3.connect(db_path)
    try:
        cursor = conn.execute(query, params)
        return cursor.fetchone()
    finally:
        conn.close()


def test_calm_card_local_file_writes_and_escapes(monkeypatch, tmp_path):
    monkeypatch.setattr(calm_card.settings, "CALM_CARD_BACKEND", "local_file")
    monkeypatch.setattr(calm_card.settings, "LOCAL_CALM_CARD_DIR", str(tmp_path))

    url = asyncio.run(
        calm_card.generate_calm_card(
            {
                "summary_bullets": ["<script>alert(1)</script>"],
                "calm_plan": ["breathe"],
                "next_action": "<b>drink water</b>",
            },
            "session-local",
            upload=True,
        )
    )

    assert url == "/calm-cards/session-local.html"
    html_path = tmp_path / "session-local.html"
    assert html_path.exists()
    html_data = html_path.read_text(encoding="utf-8")
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_data
    assert "&lt;b&gt;drink water&lt;/b&gt;" in html_data


def test_local_calm_card_route_serves_file(monkeypatch, tmp_path):
    monkeypatch.setattr(main.settings, "DATA_BACKEND", "sqlite")
    monkeypatch.setattr(main.settings, "LOCAL_DB_PATH", str(tmp_path / "local.db"))
    monkeypatch.setattr(main.settings, "CALM_CARD_BACKEND", "local_file")
    monkeypatch.setattr(main.settings, "LOCAL_CALM_CARD_DIR", str(tmp_path))
    card_file = tmp_path / "session-a.html"
    card_file.write_text("<html>ok</html>", encoding="utf-8")

    with TestClient(main.app) as client:
        response = client.get("/calm-cards/session-a.html")
        assert response.status_code == 200
        assert "ok" in response.text

        missing = client.get("/calm-cards/missing.html")
        assert missing.status_code == 404


def test_calm_card_fallback_when_upload_disabled(monkeypatch, tmp_path):
    monkeypatch.setattr(calm_card.settings, "CALM_CARD_BACKEND", "local_file")
    monkeypatch.setattr(calm_card.settings, "LOCAL_CALM_CARD_DIR", str(tmp_path))

    url = asyncio.run(
        calm_card.generate_calm_card(
            {
                "summary_bullets": ["summary"],
                "calm_plan": ["plan"],
                "next_action": "step",
            },
            "session-fallback",
            upload=False,
        )
    )
    assert url.startswith("data:text/html;base64,")
    html_data = base64.b64decode(url.split(",", 1)[1]).decode()
    assert "Your Calm Plan Card" in html_data


def test_sqlite_profile_and_session_persistence(monkeypatch, tmp_path):
    asyncio.run(_setup_sqlite(monkeypatch, tmp_path))
    db_path = tmp_path / "local.db"

    profile = asyncio.run(db.get_user_profile("u1"))
    assert profile == {}

    asyncio.run(db.update_user_profile("u1", {"tone": "calm"}))
    profile = asyncio.run(db.get_user_profile("u1"))
    assert profile == {"tone": "calm"}

    asyncio.run(db.log_session("s1", "u1", "Started session"))
    asyncio.run(db.persist_session_summary("s1", "u1", {"summary_bullets": ["a"]}))

    session_row = _query_sqlite_row(
        str(db_path),
        "SELECT user_id, summary FROM sessions WHERE session_id = ?",
        ("s1",),
    )
    assert session_row is not None
    assert session_row[0] == "u1"
    assert '"summary_bullets": ["a"]' in session_row[1]
