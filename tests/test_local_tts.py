import os
from pathlib import Path

import pytest

from app import pipeline
from app.provider_entitlements import ProviderExecutionBlocked


def test_prebuilt_moonlit_episode_storyboard_is_valid_and_routes_four_broll_scenes():
    storyboard_path = Path("assets/episodes/moonlit_meadow_18_scene.json")
    storyboard = pipeline.Storyboard.model_validate_json(
        storyboard_path.read_text(encoding="utf-8")
    )

    assert len(storyboard.scenes) == 18
    assert sum(scene.visual_role == "environment_broll" for scene in storyboard.scenes) == 4
    assert all(scene.narration_he.strip() for scene in storyboard.scenes)
    assert all(scene.image_prompt_en.strip() for scene in storyboard.scenes)


def test_animation_kit_tts_can_be_forced_to_local_piper_without_gemini(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("KAGGLE_TTS_PROVIDER", "piper-he-noa")
    monkeypatch.setattr(
        pipeline,
        "require_free_quota",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("No Gemini quota check expected.")),
    )

    assert pipeline.resolve_animation_kit_tts_provider() == "piper-he-noa"


def test_animation_kit_tts_auto_uses_piper_when_no_gemini_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert pipeline.resolve_animation_kit_tts_provider("auto") == "piper-he-noa"


def test_animation_kit_tts_auto_uses_piper_when_gemini_quota_is_not_verified(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-not-used")
    monkeypatch.setattr(pipeline, "_build_tts_model_candidates", lambda **kwargs: ["gemini-tts-test"])

    def blocked(prefix, model):
        raise ProviderExecutionBlocked("not verified")

    monkeypatch.setattr(pipeline, "require_free_quota", blocked)
    assert pipeline.resolve_animation_kit_tts_provider("auto") == "piper-he-noa"


def test_animation_kit_tts_auto_uses_gemini_only_after_zero_cost_quota_attestation(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-not-used")
    monkeypatch.setattr(pipeline, "_build_tts_model_candidates", lambda **kwargs: ["gemini-tts-test"])
    checks = []
    monkeypatch.setattr(pipeline, "require_free_quota", lambda prefix, model: checks.append((prefix, model)))

    assert pipeline.resolve_animation_kit_tts_provider("auto") == "gemini"
    assert checks == [("GEMINI_TTS", "gemini-tts-test")]


def test_explicit_gemini_tts_fails_closed_without_verified_quota(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-not-used")
    monkeypatch.setattr(pipeline, "_build_tts_model_candidates", lambda **kwargs: ["gemini-tts-test"])
    monkeypatch.setattr(
        pipeline,
        "require_free_quota",
        lambda *args, **kwargs: (_ for _ in ()).throw(ProviderExecutionBlocked("not verified")),
    )

    with pytest.raises(ProviderExecutionBlocked):
        pipeline.resolve_animation_kit_tts_provider("gemini")


def test_generate_scene_narration_can_use_piper_without_gemini(monkeypatch, tmp_path):
    called = []
    monkeypatch.setattr(
        pipeline,
        "_generate_piper_he_noa",
        lambda text, path: called.append((text, path)) or 3.75,
    )
    monkeypatch.setattr(
        pipeline,
        "_create_genai_tts_client",
        lambda: (_ for _ in ()).throw(AssertionError("Gemini client must not be created.")),
    )

    duration = pipeline.generate_scene_narration(
        text_he="שלום לילה טוב",
        voice="Sulafat",
        output_path=tmp_path / "scene.wav",
        provider="piper-he-noa",
    )

    assert duration == 3.75
    assert called[0][0] == "שלום לילה טוב"
