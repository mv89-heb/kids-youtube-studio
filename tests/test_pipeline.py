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


def _attest_free_tts_quota(monkeypatch):
    from datetime import datetime, timezone

    monkeypatch.setenv("GEMINI_TTS_FREE_QUOTA_VERIFIED", "true")
    monkeypatch.setenv("GEMINI_TTS_FREE_QUOTA_REMAINING", "20")
    monkeypatch.setenv("GEMINI_TTS_FREE_QUOTA_COST_USD", "0")
    monkeypatch.setenv("GEMINI_TTS_FREE_QUOTA_CHECKED_AT", datetime.now(timezone.utc).isoformat())
    monkeypatch.setenv("GEMINI_TTS_FREE_QUOTA_SOURCE", "https://aistudio.google.com/")
    monkeypatch.setenv("GEMINI_TTS_FREE_QUOTA_MODELS", pipeline.DEFAULT_TTS_MODEL)


def test_generate_scene_narration_uses_gemini_tts_and_writes_wav(monkeypatch, tmp_path):
    _attest_free_tts_quota(monkeypatch)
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


def test_generate_scene_narration_does_not_fallback_to_an_unverified_model(monkeypatch, tmp_path):
    _attest_free_tts_quota(monkeypatch)
    fake_interactions = _FakeInteractions([RuntimeError("404 model not found")])
    fake_client = SimpleNamespace(interactions=fake_interactions)
    out_path = tmp_path / "scene_002.wav"

    with pytest.raises(RuntimeError):
        pipeline.generate_scene_narration(
            text_he="החבר הקטן מביט בכוכבים.",
            voice="Vindemiatrix",
            output_path=out_path,
            client=fake_client,
        )

    assert [call["model"] for call in fake_interactions.calls] == [pipeline.DEFAULT_TTS_MODEL]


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
    monkeypatch.setattr(pipeline, "create_puppet_scene_clip", fake_clip)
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


def test_create_animated_scene_clip_loops_video_and_maps_hebrew_audio(monkeypatch, tmp_path):
    captured_cmds = []

    def fake_run(cmd, capture_output=True, text=True):
        captured_cmds.append(list(cmd))
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(pipeline, "resolve_binary", lambda name: name)
    monkeypatch.setattr(pipeline.subprocess, "run", fake_run)
    monkeypatch.setattr(pipeline, "probe_media_duration", lambda path: 5.0)

    # Case 1: 5.0s clip covers 4.5s narration -> straight play (no loop/stretch)
    pipeline.create_animated_scene_clip(
        video_path=tmp_path / "scene_001.mp4",
        audio_path=tmp_path / "scene_001.wav",
        audio_duration=4.5,
        output_path=tmp_path / "out_001.mp4",
        scene_number=1,
    )
    vf_1 = captured_cmds[0][captured_cmds[0].index("-vf") + 1]
    assert "fade=t=in" not in vf_1 and "fade=t=out" not in vf_1 and "setpts=" not in vf_1

    # Case 2: 5.0s clip covers 6.0s narration -> smooth slow-mo stretch (setpts)
    pipeline.create_animated_scene_clip(
        video_path=tmp_path / "scene_002.mp4",
        audio_path=tmp_path / "scene_002.wav",
        audio_duration=6.0,
        output_path=tmp_path / "out_002.mp4",
        scene_number=2,
    )
    vf_2 = captured_cmds[1][captured_cmds[1].index("-vf") + 1]
    assert "setpts=" in vf_2

    # Case 3: 5.0s clip covers 9.0s narration -> seamless ping-pong (reverse + concat)
    pipeline.create_animated_scene_clip(
        video_path=tmp_path / "scene_003.mp4",
        audio_path=tmp_path / "scene_003.wav",
        audio_duration=9.0,
        output_path=tmp_path / "out_003.mp4",
        scene_number=3,
    )
    fc_3 = captured_cmds[2][captured_cmds[2].index("-filter_complex") + 1]
    assert "reverse" in fc_3 and "concat=n=2" in fc_3 and "1:a:0" in captured_cmds[2]


def test_run_animation_kit_pipeline_builds_zip_and_cleans_work_dir(monkeypatch, tmp_path):
    import zipfile

    monkeypatch.setenv("WORK_TMP_DIR", str(tmp_path / "work"))
    preserved = {}

    storyboard = pipeline.Storyboard(
        youtube_title="החבר הקטן בערכת הנפשה",
        youtube_description="תיאור",
        tags=["ילדים"],
        character_visual_anchor_en="Original sky-blue creature",
        scenes=[
            pipeline.Scene(
                scene_number=1,
                narration_he="החבר הקטן מחייך אל הכוכבים.",
                image_prompt_en="Cozy pastel night meadow",
                motion_prompt_en="The small sky-blue creature blinks warmly and looks up at glowing stars.",
            )
        ],
    )

    def fake_img(*, output_path, **kwargs):
        output_path.write_bytes(b"jpg-bytes")
        return "gemini"

    def fake_tts(*, output_path, **kwargs):
        output_path.write_bytes(b"wav-bytes")
        return 4.2

    def on_ready(work_dir, zip_path, manifest):
        with zipfile.ZipFile(zip_path, "r") as zf:
            preserved["names"] = sorted(zf.namelist())
        preserved["manifest"] = manifest
        return {"kit_download_url": "/api/download-kit/kit001"}

    monkeypatch.setattr(pipeline, "generate_image_with_fallback", fake_img)
    monkeypatch.setattr(pipeline, "generate_scene_narration", fake_tts)

    result = pipeline.run_animation_kit_pipeline(
        job_id="kit001",
        topic="בדיקה",
        target_age="4-6",
        duration_minutes=3,
        voice="Sulafat",
        storyboard_override=storyboard,
        on_kit_ready_before_cleanup=on_ready,
    )

    assert result["mode"] == "animation_kit"
    assert result["kit_download_url"] == "/api/download-kit/kit001"
    assert preserved["names"] == [
        "audio/scene_001.wav",
        "images/scene_001.jpg",
        "kit_manifest.json",
        "motion_prompts.txt",
    ]
    assert not (tmp_path / "work" / "kit001").exists()


def test_assemble_video_from_kit_combines_animated_and_storybook_scenes(monkeypatch, tmp_path):
    import json

    monkeypatch.setenv("WORK_TMP_DIR", str(tmp_path / "work"))
    kit_dir = tmp_path / "kit_saved"
    kit_dir.mkdir()
    (kit_dir / "scene_001.jpg").write_bytes(b"img1")
    (kit_dir / "scene_002.jpg").write_bytes(b"img2")
    (kit_dir / "scene_001.wav").write_bytes(b"wav1")
    (kit_dir / "scene_002.wav").write_bytes(b"wav2")
    (kit_dir / "kit_manifest.json").write_text(
        json.dumps(
            {
                "kit_id": "abcd1234",
                "youtube_title": "פרק היברידי",
                "youtube_description": "תיאור",
                "tags": ["ילדים"],
                "voice": "Sulafat",
                "tts_provider": "gemini-tts",
                "image_providers": ["gemini", "master_ref"],
                "scene_count": 2,
                "scenes": [
                    {
                        "scene_number": 1,
                        "image_file": "scene_001.jpg",
                        "audio_file": "scene_001.wav",
                        "audio_duration": 4.0,
                        "narration_he": "סצנה ראשונה",
                        "image_prompt_en": "Scene 1",
                        "motion_prompt_en": "Motion 1",
                    },
                    {
                        "scene_number": 2,
                        "image_file": "scene_002.jpg",
                        "audio_file": "scene_002.wav",
                        "audio_duration": 4.5,
                        "narration_he": "סצנה שנייה",
                        "image_prompt_en": "Scene 2",
                        "motion_prompt_en": "Motion 2",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    uploaded_clip_1 = tmp_path / "uploaded_001.mp4"
    uploaded_clip_1.write_bytes(b"mp4-animated-1")

    called = []

    def fake_anim_clip(*, output_path, scene_number, **kwargs):
        called.append(("animated", scene_number))
        output_path.write_bytes(b"clip")
        return output_path

    def fake_still_clip(*, output_path, scene_number, **kwargs):
        called.append(("storybook", scene_number))
        output_path.write_bytes(b"clip")
        return output_path

    def fake_concat(*, output_path, **kwargs):
        output_path.write_bytes(b"final-mp4")
        return output_path

    monkeypatch.setattr(pipeline, "create_animated_scene_clip", fake_anim_clip)
    monkeypatch.setattr(pipeline, "create_scene_clip", fake_still_clip)
    monkeypatch.setattr(pipeline, "concat_and_mix_video", fake_concat)
    monkeypatch.setattr(pipeline, "probe_media_duration", lambda path: 9.4)

    result = pipeline.assemble_video_from_kit(
        job_id="asm001",
        kit_dir=kit_dir,
        animated_clips={1: uploaded_clip_1},
        auto_upload=False,
    )

    assert called == [("animated", 1), ("storybook", 2)]
    assert result["animated_scene_count"] == 1
    assert result["animated_scenes"] == [1]
    assert result["uploaded"] is False
    assert not uploaded_clip_1.exists()


def test_animation_kit_endpoints_require_auth_and_validate_kit_id(monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app

    test_client = TestClient(app)
    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")

    assert test_client.get("/api/kits").status_code == 401
    assert test_client.post("/api/generate-kit", json={"topic": "בדיקה"}).status_code == 401
    assert test_client.get("/api/download-kit/abcdef12").status_code == 401
    assert test_client.post("/api/assemble-kit/abcdef12").status_code == 401

    # Invalid / traversal kit_id must return 404 even when authenticated
    resp = test_client.get("/api/download-kit/not-a-valid-id", auth=("admin", "test-password-123"))
    assert resp.status_code == 404


def test_puppet_animator_extracts_lip_sync_and_writes_rtl_ass(tmp_path):
    import math
    import struct
    import wave
    from app import puppet_animator

    wav_path = tmp_path / "voice.wav"
    sr = 24000
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for i in range(sr):
            # Half second loud, half second quiet
            amp = 14000 if i < sr // 2 else 0
            val = int(amp * math.sin(2 * math.pi * 300 * (i / sr)))
            frames += struct.pack("<h", val)
        wf.writeframes(bytes(frames))

    envelope = puppet_animator.extract_mouth_envelope(wav_path, fps=24, total_frames=24)
    assert len(envelope) == 24
    assert max(envelope[:10]) >= 2
    assert envelope[-1] == 0

    sprite = puppet_animator.render_puppet_sprite(mood="happy", mouth_level=2, blink_state=0, target_height=200)
    assert sprite.mode == "RGBA"
    assert sprite.height == 200

    ass_path = tmp_path / "scene.ass"
    puppet_animator.write_scene_ass_subtitles("החבר הקטן מגלה יער קסום ומלא פרחים יפים.", 4.0, ass_path)
    ass_text = ass_path.read_text(encoding="utf-8")
    assert "Noto Sans Hebrew" in ass_text
    assert "\u200f" in ass_text
    assert "Dialogue:" in ass_text


def test_generate_request_supports_puppet_and_storybook_modes():
    req_default = GenerateRequest(topic="בדיקה")
    req_puppet = GenerateRequest(topic="בדיקה", animation_mode="puppet_2d")
    req_cartoon = GenerateRequest(topic="בדיקה", animation_mode="cartoon_tv")
    assert req_default.animation_mode == "storybook"
    assert req_puppet.animation_mode == "puppet_2d"
    assert req_cartoon.animation_mode == "cartoon_tv"


def test_cartoon_engine_renders_all_cast_and_dialogue_subtitles(tmp_path):
    import math
    import struct
    import wave
    from app import cartoon_engine, sound_design

    wav_path = tmp_path / "speech.wav"
    sr = 24000
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for i in range(sr):
            amp = 16000 if i < sr // 2 else 0
            val = int(amp * math.sin(2 * math.pi * 340 * (i / sr)))
            frames += struct.pack("<h", val)
        wf.writeframes(bytes(frames))

    visemes = cartoon_engine.extract_viseme_envelope(wav_path, fps=24, total_frames=24)
    assert len(visemes) == 24
    assert max(visemes[:10]) >= 3
    assert visemes[-1] == 0

    for key, palette in cartoon_engine.CHARACTER_PALETTES.items():
        rig = cartoon_engine.ArticulatedCharacterRig(palette, base_height=260)
        pose, _jump, sh_pct = cartoon_engine.compose_character_pose(
            rig,
            t=0.5,
            beat_elapsed=0.3,
            is_speaking=True,
            emotion="excited",
            action="wave",
            viseme=3,
            blink=0,
            gaze_dx=6,
            facing_left=(key == "hero"),
        )
        assert pose.mode == "RGBA"
        assert pose.width > 50 and pose.height > 80
        assert 50 <= sh_pct <= 100

    ass_path = tmp_path / "dialogue.ass"
    beats = [
        cartoon_engine.TimedBeat("hero", "אמא, בואי נשחק ביחד בגינה!", "excited", "jump", "two_shot", 0.0, 2.0),
        cartoon_engine.TimedBeat("mom", "איזה רעיון נהדר, חבר קטן!", "happy", "wave", "closeup", 2.2, 4.2),
    ]
    cartoon_engine.write_dialogue_ass_subtitles(beats, ass_path)
    ass_text = ass_path.read_text(encoding="utf-8")
    assert "Cast_hero" in ass_text and "Cast_mom" in ass_text
    assert "\u200f" in ass_text

    for sfx_kind in ("pop", "boing", "chime", "giggle_chime", "whoosh", "footsteps", "sparkle"):
        sfx_file = sound_design.synthesize_sfx(sfx_kind, tmp_path / f"{sfx_kind}.wav")
        assert sfx_file is not None and sfx_file.stat().st_size > 1000


def test_run_video_pipeline_cartoon_tv_uses_multi_character_voices_and_sfx(monkeypatch, tmp_path):
    monkeypatch.setenv("WORK_TMP_DIR", str(tmp_path / "work"))

    storyboard = pipeline.Storyboard(
        youtube_title="החבר הקטן ואבא משחקים בגינה",
        youtube_description="פרק דיאלוג חי",
        tags=["ילדים"],
        character_visual_anchor_en="Original 2D TV style",
        scenes=[
            pipeline.Scene(
                scene_number=1,
                narration_he="אבא, תראה איזה פרפר! וואו, איזה יופי!",
                image_prompt_en="Sunny pastel backyard garden with green grass and wooden fence",
                setting_time="morning",
                dialogue_beats=[
                    pipeline.DialogueBeat(
                        speaker="hero",
                        text_he="אבא, תראה איזה פרפר צבעוני!",
                        emotion="excited",
                        action="point",
                        camera_shot="wide",
                        sfx="sparkle",
                    ),
                    pipeline.DialogueBeat(
                        speaker="dad",
                        text_he="וואו, הוא באמת מיוחד מאוד!",
                        emotion="happy",
                        action="nod",
                        camera_shot="closeup",
                        sfx="chime",
                    ),
                ],
            )
        ],
    )

    tts_calls = []
    rendered_beats = []

    def fake_image_gen(*, output_path, **kwargs):
        Image.new("RGB", (1280, 720), (210, 235, 215)).save(output_path, format="JPEG")
        return "gemini"

    def fake_tts(*, text_he, voice, output_path, style_override=None, **kwargs):
        tts_calls.append((voice, text_he, style_override))
        output_path.write_bytes(b"wav-bytes")
        return 2.4

    def fake_mix(*, beat_audio_paths, beat_durations, beat_sfx, output_wav_path, **kwargs):
        output_wav_path.write_bytes(b"mixed-wav")
        return output_wav_path, [(0.0, 2.4), (2.6, 5.0)], 5.38

    def fake_cartoon_clip(*, output_path, timed_beats, setting_time, **kwargs):
        rendered_beats.extend(timed_beats)
        assert setting_time == "morning"
        output_path.write_bytes(b"mp4-bytes")
        return output_path

    bumper_kinds = []

    def fake_bumper(*, kind, output_path, **kwargs):
        bumper_kinds.append(kind)
        output_path.write_bytes(b"bumper-mp4")
        return output_path

    concat_kwargs = {}

    def fake_concat(*, output_path, **kwargs):
        concat_kwargs.update(kwargs)
        output_path.write_bytes(b"final-mp4")
        return output_path

    thumb_called = []

    def fake_thumb(*, output_path, co_star, **kwargs):
        thumb_called.append(co_star)
        output_path.write_bytes(b"thumb-jpg")
        return output_path

    short_called = []

    def fake_short(*, output_path, episode_title, **kwargs):
        short_called.append(episode_title)
        output_path.write_bytes(b"short-mp4")
        return output_path

    monkeypatch.setattr(pipeline, "generate_image_with_fallback", fake_image_gen)
    monkeypatch.setattr(pipeline, "generate_scene_narration", fake_tts)
    monkeypatch.setattr(pipeline, "build_scene_dialogue_audio", fake_mix)
    monkeypatch.setattr(pipeline, "create_cartoon_tv_scene_clip", fake_cartoon_clip)
    monkeypatch.setattr(pipeline, "create_series_bumper_clip", fake_bumper)
    monkeypatch.setattr(pipeline, "generate_episode_thumbnail", fake_thumb)
    monkeypatch.setattr(pipeline, "create_vertical_short_from_episode", fake_short)
    monkeypatch.setattr(pipeline, "concat_and_mix_video", fake_concat)
    monkeypatch.setattr(pipeline, "probe_media_duration", lambda path: 12.58)
    monkeypatch.setattr(pipeline, "resolve_binary", lambda name: name)

    result = pipeline.run_video_pipeline(
        job_id="cartoon01",
        topic="בדיקה",
        target_age="4-6",
        duration_minutes=3,
        voice="Sulafat",
        auto_upload=False,
        animation_mode="cartoon_tv",
        storyboard_override=storyboard,
    )

    assert result["animation_mode"] == "cartoon_tv"
    assert [c[0] for c in tts_calls] == ["Leda", "Achird"]
    assert all(c[2] is not None for c in tts_calls)
    assert len(rendered_beats) == 2
    assert rendered_beats[0].speaker == "hero" and rendered_beats[1].speaker == "dad"
    assert bumper_kinds == ["intro", "outro"]
    assert thumb_called == ["dad"]
    assert short_called == ["החבר הקטן ואבא משחקים בגינה"]
    assert concat_kwargs.get("use_procedural_bed") is True
    assert concat_kwargs.get("auto_duck") is True
    assert concat_kwargs.get("cartoon_transitions") is False


def test_create_vertical_short_builds_9x16_ffmpeg_pipeline(monkeypatch, tmp_path):
    captured_cmd = []

    def fake_run(cmd, capture_output=True, text=True):
        captured_cmd.extend(cmd)
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(pipeline, "resolve_binary", lambda name: name)
    monkeypatch.setattr(pipeline, "probe_media_duration", lambda path: 180.0)
    monkeypatch.setattr(pipeline.subprocess, "run", fake_run)

    out_short = tmp_path / "short.mp4"
    pipeline.create_vertical_short_from_episode(
        source_video_path=tmp_path / "full.mp4",
        episode_title="החבר הקטן בגינה",
        output_path=out_short,
    )

    fc = captured_cmd[captured_cmd.index("-filter_complex") + 1]
    assert "scale=720:1280" in fc
    assert "boxblur=" in fc
    assert "ass=" in fc
    assert not out_short.with_suffix(".short.ass").exists()


def test_sound_design_jingles_mood_inference_and_props(tmp_path):
    from app import cartoon_engine, sound_design

    intro_wav = sound_design.synthesize_theme_jingle(tmp_path / "intro.wav", kind="intro")
    outro_wav = sound_design.synthesize_theme_jingle(tmp_path / "outro.wav", kind="outro")
    assert intro_wav.stat().st_size > 100_000
    assert outro_wav.stat().st_size > 100_000

    for mood in ("playful", "bedtime", "curious"):
        bed_wav = sound_design.synthesize_cartoon_music_bed(tmp_path / f"bed_{mood}.wav", loop_seconds=8.0, mood=mood)
        assert bed_wav.stat().st_size > 300_000

    assert sound_design.infer_episode_music_mood("לילה טוב חלומות", "") == "bedtime"
    assert sound_design.infer_episode_music_mood("מסע בעולם הצבעים", "") == "curious"
    assert sound_design.infer_episode_music_mood("לומדים לשתף במשחק", "") == "playful"

    assert cartoon_engine.infer_scene_prop("תראה איזה פרפר!", "") == "butterfly"
    assert cartoon_engine.infer_scene_prop("אמבטיית בועות", "") == "bubbles"
    assert cartoon_engine.infer_scene_prop("רעמים וגשם בחלון", "") == "rain"
    assert cartoon_engine.infer_scene_prop("", "night sky", setting_time="night") == "stars_moon"

def test_image_generation_prefers_pollinations_without_creating_gemini_client(monkeypatch, tmp_path):
    output = tmp_path / "preferred.jpg"
    calls = []

    def fake_pollinations(**kwargs):
        calls.append("pollinations")
        Image.new("RGB", (1280, 720), (20, 30, 40)).save(kwargs["output_path"], format="JPEG")
        return kwargs["output_path"]

    def forbidden_gemini_client():
        raise AssertionError("Gemini must not be initialized when the free provider succeeds.")

    monkeypatch.setattr(pipeline, "_download_pollinations_image", fake_pollinations)
    monkeypatch.setattr(pipeline, "_create_genai_client", forbidden_gemini_client)
    monkeypatch.setenv("GEMINI_IMAGE_FALLBACK_ENABLED", "true")

    provider = pipeline.generate_image_with_fallback("test scene", output)

    assert provider == "pollinations"
    assert calls == ["pollinations"]
    assert output.is_file()


def test_image_generation_does_not_call_gemini_when_fallback_flag_is_off(monkeypatch, tmp_path):
    def unavailable_pollinations(**kwargs):
        raise RuntimeError("free provider unavailable")

    def forbidden_gemini_client():
        raise AssertionError("Gemini must remain untouched when fallback is disabled.")

    monkeypatch.setattr(pipeline, "_download_pollinations_image", unavailable_pollinations)
    monkeypatch.setattr(pipeline, "_create_genai_client", forbidden_gemini_client)
    monkeypatch.delenv("GEMINI_IMAGE_FALLBACK_ENABLED", raising=False)

    with pytest.raises(RuntimeError, match="לא נשלחה בקשת Gemini"):
        pipeline.generate_image_with_fallback("test scene", tmp_path / "blocked.jpg")


def test_image_generation_gemini_last_resort_requires_free_quota(monkeypatch, tmp_path):
    def unavailable_pollinations(**kwargs):
        raise RuntimeError("free provider unavailable")

    fake_interactions = _FakeInteractions([RuntimeError("should not reach provider")])
    fake_client = SimpleNamespace(interactions=fake_interactions)
    quota_checks = []

    def fake_require_free_quota(prefix, model):
        quota_checks.append((prefix, model))

    monkeypatch.setattr(pipeline, "_download_pollinations_image", unavailable_pollinations)
    monkeypatch.setattr(pipeline, "require_free_quota", fake_require_free_quota)
    monkeypatch.setenv("GEMINI_IMAGE_FALLBACK_ENABLED", "true")

    with pytest.raises(RuntimeError, match="נכשלה גם במוצא האחרון"):
        pipeline.generate_image_with_fallback("test scene", tmp_path / "fallback.jpg", client=fake_client)

    assert quota_checks == [("GEMINI_IMAGE", pipeline.DEFAULT_IMAGE_MODEL)]
    assert len(fake_interactions.calls) == 1
    assert fake_interactions.calls[0]["model"] == pipeline.DEFAULT_IMAGE_MODEL



def test_generate_piper_he_noa_uses_documented_cli_and_writes_audio(monkeypatch, tmp_path):
    model_path = tmp_path / "he_IL-noa-medium.onnx"
    config_path = tmp_path / "he_IL-noa-medium.onnx.json"
    output_path = tmp_path / "scene_001.wav"
    model_path.write_bytes(b"model")
    config_path.write_text("{}", encoding="utf-8")
    captured = {}

    monkeypatch.setattr(pipeline.shutil, "which", lambda name: "/usr/bin/piper" if name == "piper" else None)
    monkeypatch.setattr(
        pipeline,
        "_ensure_piper_he_noa_assets",
        lambda: (model_path, config_path),
    )

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured["kwargs"] = kwargs
        output_path.write_bytes(b"RIFF" + b"0" * 2048)
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    monkeypatch.setattr(pipeline.subprocess, "run", fake_run)
    monkeypatch.setattr(pipeline, "probe_media_duration", lambda path: 3.75)

    duration = pipeline._generate_piper_he_noa("שלום ילדים", output_path)

    assert duration == 3.75
    assert captured["command"] == [
        "/usr/bin/piper",
        "--model",
        str(model_path),
        "--output_file",
        str(output_path),
    ]
    assert captured["kwargs"]["input"] == "שלום ילדים\\n"
    assert output_path.is_file()
