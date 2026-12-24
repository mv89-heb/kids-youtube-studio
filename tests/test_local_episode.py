"""Local free production route: no Gemini, varied scenes, Hebrew block reasons."""
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.local_episode import (
    paint_background,
    photo_scene_base,
    render_scene_frame,
    scene_base_image,
    scene_visual_plan,
    synth_music_pad,
)
from app.main import app

client = TestClient(app)


def _scene(number, role="character_action", setting_time="night"):
    return SimpleNamespace(
        scene_number=number,
        visual_role=role,
        setting_time=setting_time,
        image_prompt_en="moonlit meadow path, no watermark",
        narration_he="החבר הקטן טייל בשביל הרך שבאחו",
    )


def test_visual_plans_vary_across_scenes():
    plans = [scene_visual_plan(_scene(n)) for n in range(1, 13)]
    assert len({p.camera_move for p in plans}) >= 4
    assert len({p.shot for p in plans}) == 3
    assert len({p.character_side for p in plans}) == 3
    # "watermark" must not be mistaken for a pond/water setting.
    assert all(p.setting != "pond" for p in plans)


def test_render_frame_and_bases_produce_images(tmp_path):
    plan = scene_visual_plan(_scene(3))
    base = scene_base_image(plan, _scene(3), 640, 360)
    frame = render_scene_frame(base, plan, "שלום עולם קטן", 1.0, 4.0, (640, 360))
    assert frame.size == (640, 360)
    broll = scene_base_image(plan, _scene(3, role="environment_broll"), 640, 360)
    assert broll.size == (640, 360)
    assert paint_background(plan, 320, 180).size == (320, 180)
    assert photo_scene_base(plan, 320, 180).size == (320, 180)
    music = synth_music_pad(tmp_path / "pad.wav", 2.0)
    assert music.stat().st_size > 10_000


def test_local_generate_requires_auth(monkeypatch):
    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    assert client.post("/api/generate-local", json={"topic": "בדיקה"}).status_code == 401


def test_local_generate_starts_without_gemini(monkeypatch):
    from app import main

    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("MEDIA_FREE_QUOTA_EVIDENCE_JSON", raising=False)
    started = {}
    monkeypatch.setattr(
        main, "run_local_episode",
        lambda **kwargs: started.update(kwargs) or {"youtube_title": "בדיקה", "scene_count": 18},
    )
    response = client.post(
        "/api/generate-local",
        auth=("admin", "test-password-123"),
        json={"topic": "פרק מקומי", "auto_upload": False},
    )
    assert response.status_code == 200
    assert response.json()["engine"] == "local_free"
    job_id = response.json()["job_id"]
    with main._JOBS_LOCK:
        job = main._JOBS.pop(job_id, None)
    assert job is not None and job["mode"] == "local_free"


def test_gemini_block_reason_is_detailed_hebrew(monkeypatch):
    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.delenv("MEDIA_FREE_QUOTA_EVIDENCE_JSON", raising=False)
    response = client.post(
        "/api/generate",
        auth=("admin", "test-password-123"),
        json={"topic": "בדיקת חסימה", "auto_upload": False},
    )
    assert response.status_code == 503
    assert "הפקת Gemini חסומה" in response.text
    assert "מסלול המקומי החינמי" in response.text


def test_piper_in_requirements():
    from pathlib import Path

    requirements = Path("requirements.txt").read_text(encoding="utf-8")
    assert "piper-tts" in requirements
