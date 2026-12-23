import json
from pathlib import Path

from app import pipeline
from scripts import build_hyperframes_scenes as builder


def _storyboard(path: Path) -> Path:
    data = {
        "youtube_title": "סיפור בדיקה",
        "youtube_description": "בדיקה",
        "tags": ["ילדים"],
        "character_visual_anchor_en": "Original storybook character",
        "scenes": [
            {
                "scene_number": 1,
                "story_step": "החבר יוצא לטיול",
                "visual_role": "character_action",
                "setting_time": "night",
                "narration_he": "החבר הקטן יצא לטיול שקט באחו.",
                "image_prompt_en": "A calm storybook meadow",
            },
            {
                "scene_number": 2,
                "story_step": "הרוח נושבת",
                "visual_role": "environment_broll",
                "setting_time": "night",
                "narration_he": "רוח רכה הזיזה את העשב לאט.",
                "image_prompt_en": "Gentle grass and moonlight",
            },
            {
                "scene_number": 3,
                "story_step": "הירח מאיר",
                "visual_role": "environment_broll",
                "setting_time": "night",
                "narration_he": "הירח האיר את השביל באור רך.",
                "image_prompt_en": "Moon over a meadow",
            },
        ],
    }
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def test_build_hyperframes_scenes_is_audio_first_rtl_and_respects_limit(monkeypatch, tmp_path):
    storyboard_path = _storyboard(tmp_path / "story.json")
    template_path = Path(builder.DEFAULT_TEMPLATE)
    master = tmp_path / "master.jpg"
    master.write_bytes(b"master-art")
    monkeypatch.setattr(pipeline, "CHARACTER_MASTER_REF_PATH", master)

    calls = []

    def fake_tts(*, text_he, voice, output_path, client, provider):
        calls.append((text_he, voice, client, provider))
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"R" * 2048)
        return 3.2

    def fake_character(*, master_image_path, output_path, scene_number, setting_time):
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"character-image")

    def fake_environment(*, output_path, scene_number, setting_time, image_prompt_en):
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"environment-image")

    monkeypatch.setattr(pipeline, "generate_scene_narration", fake_tts)
    monkeypatch.setattr(pipeline, "_create_reused_scene_keyframe", fake_character)
    monkeypatch.setattr(pipeline, "_create_procedural_environment_keyframe", fake_environment)
    monkeypatch.setattr(builder, "probe_audio_duration", lambda _path: 3.2)

    output_dir = tmp_path / "out"
    built = builder.build_scenes(
        storyboard_path=storyboard_path,
        limit=3,
        output_dir=output_dir,
        template_path=template_path,
    )

    assert len(built) == 3
    assert len(calls) == 3
    assert all(call[1:] == ("Noa", None, "piper-he-noa") for call in calls)
    first_html = (output_dir / "scene-001" / "index.html").read_text(encoding="utf-8")
    assert 'lang="he" dir="rtl"' in first_html
    assert 'data-duration="4.000000"' in first_html
    assert 'src="assets/narration.wav"' in first_html
    assert 'class="clip"' in first_html
    assert "data-no-timeline" in first_html
    assert "@keyframes gentle-camera-drift" in first_html
    assert "@keyframes caption-soft-in" in first_html
    assert "החבר יוצא לטיול" in first_html
    assert (output_dir / "build_manifest.json").is_file()
    manifest = json.loads((output_dir / "build_manifest.json").read_text(encoding="utf-8"))
    assert manifest["tts_provider"] == "piper-he-noa"
    assert manifest["youtube_auto_upload"] is False


def test_build_hyperframes_scenes_reuses_existing_wav(monkeypatch, tmp_path):
    storyboard_path = _storyboard(tmp_path / "story.json")
    master = tmp_path / "master.jpg"
    master.write_bytes(b"master-art")
    monkeypatch.setattr(pipeline, "CHARACTER_MASTER_REF_PATH", master)

    def fake_image(*, output_path, **kwargs):
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"image")

    monkeypatch.setattr(pipeline, "_create_reused_scene_keyframe", fake_image)
    monkeypatch.setattr(pipeline, "_create_procedural_environment_keyframe", fake_image)
    monkeypatch.setattr(builder, "probe_audio_duration", lambda _path: 2.5)

    output_dir = tmp_path / "out"
    existing_audio = output_dir / "scene-001" / "assets" / "narration.wav"
    existing_audio.parent.mkdir(parents=True)
    existing_audio.write_bytes(b"W" * 2048)

    def should_not_synthesize(**kwargs):
        raise AssertionError("A valid existing WAV should be reused.")

    monkeypatch.setattr(pipeline, "generate_scene_narration", should_not_synthesize)
    builder.build_scenes(
        storyboard_path=storyboard_path,
        limit=1,
        output_dir=output_dir,
        template_path=Path(builder.DEFAULT_TEMPLATE),
    )
    assert existing_audio.is_file()
