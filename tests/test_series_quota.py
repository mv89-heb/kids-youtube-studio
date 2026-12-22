from datetime import datetime, timezone

from app import series


def test_episode_suggestions_use_curated_fallback_without_verified_quota(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.delenv("GEMINI_TEXT_FREE_QUOTA_VERIFIED", raising=False)

    def unexpected_client(*args, **kwargs):
        raise AssertionError("Gemini client must not be created without verified free quota.")

    monkeypatch.setattr(series.genai, "Client", unexpected_client)
    ideas, source = series.suggest_new_episodes(count=3)
    assert source == "curated"
    assert len(ideas) == 3


def test_episode_suggestions_use_only_the_attested_model(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("GEMINI_TEXT_MODEL", "gemini-test-text")
    monkeypatch.setenv("GEMINI_TEXT_FREE_QUOTA_VERIFIED", "true")
    monkeypatch.setenv("GEMINI_TEXT_FREE_QUOTA_REMAINING", "5")
    monkeypatch.setenv("GEMINI_TEXT_FREE_QUOTA_COST_USD", "0")
    monkeypatch.setenv("GEMINI_TEXT_FREE_QUOTA_CHECKED_AT", datetime.now(timezone.utc).isoformat())
    monkeypatch.setenv("GEMINI_TEXT_FREE_QUOTA_SOURCE", "https://aistudio.google.com/")
    monkeypatch.setenv("GEMINI_TEXT_FREE_QUOTA_MODELS", "gemini-test-text")
    calls = []

    class FakeInteractions:
        def create(self, **kwargs):
            calls.append(kwargs["model"])
            return type("Response", (), {"output_text": ""})()

    class FakeClient:
        def __init__(self, **kwargs):
            self.interactions = FakeInteractions()

    monkeypatch.setattr(series.genai, "Client", FakeClient)
    ideas, source = series.suggest_new_episodes(count=3)
    assert source == "curated"
    assert ideas
    assert calls == ["gemini-test-text"]
