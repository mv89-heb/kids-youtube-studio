import base64
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from app import automation_store, pipeline
from app.main import GenerateRequest


def _fake_wav_bytes() -> bytes:
    # Minimal valid-length bytes (>128B) representing a WAV payload
    return b"RIFF" + b"\x00" * 200


class _FakeInteractions:
    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        next_item = self._responses.pop(0)
        if isinstance(next_item, Exception):
            raise next_item
        return next_item


def test_normalize_voice_maps_legacy_and_defaults():
    assert pipeline.normalize_voice("Sulafat") == "Sulafat"
    assert pipeline.normalize_voice("Vindemiatrix") == "Vindemiatrix"
    assert pipeline.normalize_voice("he-IL-HilaNeural") == "Sulafat"
    assert pipeline.normalize_voice("he-IL-AvriNeural") == "Achird"
    assert pipeline.normalize_voice("unknown-voice") == "Sulafat"


def test_generate_scene_narration_uses_gemini_tts_and_writes_wav(monkeypatch, tmp_path):
    wav_data = _fake_wav_bytes()
    fake_interaction = SimpleNamespace(
        output_audio=SimpleNamespace(data=base64.b64encode(wav_data).decode("ascii"))
    )
    fake_interactions = _FakeInteractions([fake_interaction])
    fake_client = SimpleNamespace(interactions=fake_interactions)

    monkeypatch.setattr(pipeline, "probe_media_duration", lambda path: 4.25)

    out_path = tmp_path / "scene_001.wav"
    duration = pipeline.generate_scene_narration(
        text_he="שלום ילדים, היום נצא להרפתקה רגועה ביער.",
        voice="he-IL-HilaNeural",
        output_path=out_path,
        client=fake_client,
    )

    assert duration == 4.25
    assert out_path.read_bytes() == wav_data
    assert len(fake_interactions.calls) == 1
    call = fake_interactions.calls[0]
    assert call["model"] == pipeline.DEFAULT_TTS_MODEL
    assert call["response_format"] == {"type": "audio"}
    assert call["generation_config"] == {"speech_config": [{"voice": "Sulafat"}]}
    content_item = call["input"][0]["content"][0]
    assert content_item["text"] == "שלום ילדים, היום נצא להרפתקה רגועה ביער."
    assert content_item["annotations"][0]["type"] == "speech_metadata"


def test_generate_scene_narration_falls_back_to_flash_tts_on_unavailable(monkeypatch, tmp_path):
    wav_data = _fake_wav_bytes()
    fake_interaction = SimpleNamespace(
        output_audio=SimpleNamespace(data=base64.b64encode(wav_data).decode("ascii"))
    )
    fake_interactions = _FakeInteractions(
        [
            RuntimeError("404 model not found: gemini-3.8-flash-lite-tts"),
            fake_interaction,
        ]
    )
    fake_client = SimpleNamespace(interactions=fake_interactions)
    monkeypatch.setattr(pipeline, "probe_media_duration", lambda path: 3.5)

    out_path = tmp_path / "scene_002.wav"
    duration = pipeline.generate_scene_narration(
        text_he="החבר הקטן מביט בכוכבים.",
        voice="Vindemiatrix",
        output_path=out_path,
        client=fake_client,
    )

    assert duration == 3.5
    assert [c["model"] for c in fake_interactions.calls] == [
        "gemini-3.8-flash-lite-tts",
        "gemini-3.8-flash-tts",
    ]


def test_bg_music_readiness_is_evaluated_dynamically(monkeypatch, tmp_path):
    fake_music = tmp_path / "bg_music.mp3"
    fake_music.write_bytes(b"mp3-bytes")
    monkeypatch.setattr(pipeline, "BG_MUSIC_ASSET_PATH", fake_music)

    monkeypatch.setenv("BG_MUSIC_LICENSE_CONFIRMED", "false")
    assert pipeline.get_bg_music_path() is None
    assert pipeline.is_bg_music_ready() is False

    monkeypatch.setenv("BG_MUSIC_LICENSE_CONFIRMED", "true")
    assert pipeline.get_bg_music_path() == fake_music
    assert pipeline.is_bg_music_ready() is True


def test_create_scene_clip_uses_render_safe_zoompan_canvas_and_threads(monkeypatch, tmp_path):
    captured_cmd = []

    def fake_run(cmd, capture_output=True, text=True):
        captured_cmd.extend(cmd)
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(pipeline, "resolve_binary", lambda name: name)
    monkeypatch.setattr(pipeline.subprocess, "run", fake_run)

    pipeline.create_scene_clip(
        image_path=tmp_path / "scene_001.jpg",
        audio_path=tmp_path / "scene_001.wav",
        audio_duration=5.0,
        output_path=tmp_path / "scene_001.mp4",
        scene_number=1,
    )

    assert "-threads" in captured_cmd
    vf_arg = captured_cmd[captured_cmd.index("-vf") + 1]
    assert "scale=1600:900" in vf_arg
    assert "2560:1440" not in vf_arg


def test_character_master_reference_asset_exists_and_is_1280x720():
    assert pipeline.CHARACTER_MASTER_REF_PATH.is_file()
    with Image.open(pipeline.CHARACTER_MASTER_REF_PATH) as img:
        assert img.size == (1280, 720)


def test_generate_request_accepts_gemini_and_legacy_voices():
    req_new = GenerateRequest(topic="סיפור בדיקה", voice="Vindemiatrix")
    req_legacy = GenerateRequest(topic="סיפור בדיקה", voice="he-IL-HilaNeural")
    assert req_new.voice == "Vindemiatrix"
    assert req_legacy.voice == "he-IL-HilaNeural"


def test_automation_store_allows_retry_when_previous_status_was_deferred(monkeypatch):
    executed_sql = []

    class _FakeCursor:
        def fetchone(self):
            return {"run_date": "2026-12-14"}

    class _FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def execute(self, sql, params):
            executed_sql.append(sql)
            return _FakeCursor()

    monkeypatch.setattr(automation_store, "_connect", lambda: _FakeConn())

    from datetime import date

    created = automation_store.record_scheduled_run(
        run_date=date(2026, 12, 14),
        title="פרק בדיקה",
        topic="סיפור בדיקה",
        source="curated",
    )
    assert created is True
    assert "WHERE studio_automation_runs.status IN ('deferred', 'failed')" in executed_sql[0]


def test_pollinations_fallback_blocks_youtube_upload_when_unapproved(monkeypatch, tmp_path):
    import json

    manifest = tmp_path / "rights.json"
    manifest.write_text(
        json.dumps(
            {
                "approved_for_publication": True,
                "approved_by": "owner",
                "reviewed_at": "2026-12-14",
                "assets": [
                    {
                        "type": "image_generation",
                        "provider": "Google Gemini API",
                        "license": "Gemini API Terms",
                        "evidence_url": "https://ai.google.dev/gemini-api/terms",
                        "commercial_use_confirmed": True,
                    },
                    {
                        "type": "voice",
                        "provider": "Google Gemini API",
                        "license": "Gemini API Terms",
                        "evidence_url": "https://ai.google.dev/gemini-api/terms",
                        "commercial_use_confirmed": True,
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("CONTENT_RIGHTS_MANIFEST_PATH", str(manifest))
    monkeypatch.setenv("WORK_TMP_DIR", str(tmp_path / "work"))

    storyboard = pipeline.Storyboard(
        youtube_title="החבר הקטן בבדיקה",
        youtube_description="תיאור בדיקה",
        tags=["ילדים"],
        character_visual_anchor_en="Original sky-blue creature",
        scenes=[
            pipeline.Scene(
                scene_number=1,
                narration_he="שלום חברים, היום נבדוק את ההגנה שלנו.",
                image_prompt_en="Cozy pastel meadow scene",
            )
        ],
    )

    def fake_image_gen(*, output_path, **kwargs):
        output_path.write_bytes(b"fake-jpg")
        return "pollinations"

    def fake_tts(*, output_path, **kwargs):
        output_path.write_bytes(b"fake-wav")
        return 3.0

    def fake_clip(*, output_path, **kwargs):
        output_path.write_bytes(b"fake-mp4")
        return output_path

    def fake_concat(*, output_path, **kwargs):
        output_path.write_bytes(b"fake-final-mp4")
        return output_path

    def should_not_upload(**kwargs):
        raise AssertionError("upload_video_to_youtube must not run when unapproved Pollinations was used.")

    monkeypatch.setattr(pipeline, "generate_image_with_fallback", fake_image_gen)
    monkeypatch.setattr(pipeline, "generate_scene_narration", fake_tts)
    monkeypatch.setattr(pipeline, "create_scene_clip", fake_clip)
    monkeypatch.setattr(pipeline, "concat_and_mix_video", fake_concat)
    monkeypatch.setattr(pipeline, "probe_media_duration", lambda path: 3.45)
    monkeypatch.setattr(pipeline, "upload_video_to_youtube", should_not_upload)

    result = pipeline.run_video_pipeline(
        job_id="test-pollinations-block",
        topic="בדיקה",
        target_age="4-6",
        duration_minutes=3,
        voice="Sulafat",
        privacy_status="private",
        auto_upload=True,
        series_character_lock=True,
        storyboard_override=storyboard,
    )

    assert result["uploaded"] is False
    assert result["upload_blocked_reason"] is not None
    assert "Pollinations" in result["upload_blocked_reason"]
    assert "pollinations" in result["image_providers"]


def test_is_provider_approved_for_upload_matches_explicit_provider(monkeypatch, tmp_path):
    import json
    from app.rights import is_provider_approved_for_upload

    manifest = tmp_path / "rights.json"
    manifest.write_text(
        json.dumps(
            {
                "approved_for_publication": True,
                "approved_by": "owner",
                "reviewed_at": "2026-12-14",
                "assets": [
                    {
                        "type": "image_generation",
                        "provider": "Pollinations AI",
                        "license": "Commercial Terms",
                        "evidence_url": "https://pollinations.ai/terms",
                        "commercial_use_confirmed": True,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("CONTENT_RIGHTS_MANIFEST_PATH", str(manifest))

    assert is_provider_approved_for_upload("image_generation", "pollinations") is True
    assert is_provider_approved_for_upload("image_generation", "gemini") is False
