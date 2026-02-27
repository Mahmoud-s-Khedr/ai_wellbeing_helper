import pytest
from types import SimpleNamespace

from backend.core.config import settings


def test_health_check_endpoint():
    # A simple structural test to ensure imports work
    assert settings.PROJECT_NAME == "AI Wellbeing Helper API"


@pytest.mark.asyncio
async def test_session_summary_default():
    # Test that the summary fallback works on model failure.
    from backend.core import summary

    async def _generate_content(**kwargs):
        raise RuntimeError("forced test failure")

    summary._client = SimpleNamespace(
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=_generate_content))
    )
    data = await summary.generate_session_summary(["I feel stressed"], "user_1")
    assert "summary_bullets" in data
    assert "calm_plan" in data
    assert "next_action" in data


@pytest.mark.asyncio
async def test_session_summary_fills_missing_keys(monkeypatch):
    """AI response with missing/wrong-type keys should receive safe defaults."""
    from backend.core import summary

    async def _generate_content(**_kwargs):
        # Return JSON that omits expected keys entirely.
        return SimpleNamespace(text='{"unrelated_key": "value"}')

    summary._client = SimpleNamespace(
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=_generate_content))
    )
    data = await summary.generate_session_summary(["some text"], "user_1")
    assert isinstance(data.get("summary_bullets"), list)
    assert isinstance(data.get("calm_plan"), list)
    assert isinstance(data.get("next_action"), str)


@pytest.mark.asyncio
async def test_session_summary_rejects_wrong_type_fields(monkeypatch):
    """AI response with wrong-type fields should be replaced with safe defaults."""
    from backend.core import summary

    async def _generate_content(**_kwargs):
        # summary_bullets is a string instead of a list; calm_plan is an int.
        return SimpleNamespace(
            text='{"summary_bullets": "bad", "calm_plan": 42, "next_action": "ok"}'
        )

    summary._client = SimpleNamespace(
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=_generate_content))
    )
    data = await summary.generate_session_summary(["some text"], "user_1")
    assert isinstance(data["summary_bullets"], list)
    assert isinstance(data["calm_plan"], list)
    assert data["next_action"] == "ok"


def test_settings_loads_backend_env_first():
    env_files = settings.model_config.get("env_file")
    assert isinstance(env_files, tuple)
    assert any(path.endswith("backend/.env") for path in env_files)


@pytest.mark.asyncio
async def test_session_summary_persistence_toggle(monkeypatch):
    from backend.core import summary

    persist_calls = []

    async def _generate_content(**_kwargs):
        return SimpleNamespace(
            text='{"summary_bullets":["a"],"calm_plan":["b"],"next_action":"c"}'
        )

    async def _persist(session_id, user_id, data):
        persist_calls.append((session_id, user_id, data))

    summary._client = SimpleNamespace(
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=_generate_content))
    )
    monkeypatch.setattr(summary, "persist_session_summary", _persist)

    await summary.generate_session_summary(["hello"], "user_1", persist=False)
    await summary.generate_session_summary(
        ["hello"], "user_1", persist=True, session_id="session-1"
    )

    assert len(persist_calls) == 1
    assert persist_calls[0][0] == "session-1"
