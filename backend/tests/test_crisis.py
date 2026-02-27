import time
from types import SimpleNamespace

import pytest

from backend.core import crisis


@pytest.fixture(autouse=True)
def reset_crisis_state(monkeypatch):
    monkeypatch.setattr(crisis, "_cooldown_until_epoch", 0.0)
    monkeypatch.setattr(crisis, "_client", None)


@pytest.mark.asyncio
async def test_quota_error_enters_cooldown_and_uses_fallback(monkeypatch):
    class QuotaModels:
        async def generate_content(self, **_kwargs):
            raise RuntimeError(
                "429 RESOURCE_EXHAUSTED: quota exceeded. Please retry in 12.2s."
            )

    fake_client = SimpleNamespace(aio=SimpleNamespace(models=QuotaModels()))
    monkeypatch.setattr(crisis, "_client", fake_client)

    result = await crisis.analyze_for_crisis("I want to hurt myself")

    assert result.degraded is True
    assert result.source == "keyword_fallback"
    assert result.retry_after_seconds == 13
    assert result.is_crisis is True
    assert crisis._cooldown_until_epoch > time.time()


@pytest.mark.asyncio
async def test_cooldown_skips_remote_crisis_call(monkeypatch):
    calls = {"count": 0}

    class TrackingModels:
        async def generate_content(self, **_kwargs):
            calls["count"] += 1
            return SimpleNamespace(text='{"is_crisis": false}')

    fake_client = SimpleNamespace(aio=SimpleNamespace(models=TrackingModels()))
    monkeypatch.setattr(crisis, "_client", fake_client)
    monkeypatch.setattr(crisis, "_cooldown_until_epoch", time.time() + 25)

    result = await crisis.analyze_for_crisis("this is a normal sentence")

    assert result.degraded is True
    assert result.is_crisis is False
    assert calls["count"] == 0


@pytest.mark.asyncio
async def test_keyword_fallback_covers_english_and_arabic(monkeypatch):
    monkeypatch.setattr(crisis, "_cooldown_until_epoch", time.time() + 25)

    english = await crisis.analyze_for_crisis("I want to kill myself")
    arabic = await crisis.analyze_for_crisis("لا أريد أن أعيش")
    neutral = await crisis.analyze_for_crisis("I will drink water and rest")

    assert english.is_crisis is True
    assert arabic.is_crisis is True
    assert neutral.is_crisis is False
