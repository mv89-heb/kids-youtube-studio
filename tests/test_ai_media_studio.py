"""Tests that paid Lyria/Omni routes are blocked, plus free TTS/UI behavior."""

from __future__ import annotations

import base64
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import ai_media_studio, main, pipeline

client = TestClient(main.app)


def _attest_quota(monkeypatch, prefix, model):
    from datetime import datetime, timezone

    monkeypatch.setenv(f"{prefix}_FREE_QUOTA_VERIFIED", "true")
    monkeypatch.setenv(f"{prefix}_FREE_QUOTA_REMAINING", "10")
    monkeypatch.setenv(f"{prefix}_FREE_QUOTA_COST_USD", "0")
    monkeypatch.setenv(f"{prefix}_FREE_QUOTA_CHECKED_AT", datetime.now(timezone.utc).isoformat())
    monkeypatch.setenv(f"{prefix}_FREE_QUOTA_SOURCE", "https://aistudio.google.com/")
    monkeypatch.setenv(f"{prefix}_FREE_QUOTA_MODELS", model)


def test_generate_lyria_music_is_blocked_even_with_quota_evidence(monkeypatch, tmp_path):
    _attest_quota(monkeypatch, "GEMINI_LYRIA", ai_media_studio.LYRIA_MODEL)

    class ForbiddenClient:
        @property
        def interactions(self):
            raise AssertionError("Paid Lyria client must never be touched in $0 mode.")

    with pytest.raises(Exception, match="בתשלום בלבד"):
        ai_media_studio.generate_lyria_music(
            tmp_path / "song.mp3", mood="bedtime", client=ForbiddenClient()
        )
    assert not (tmp_path / "song.mp3").exists()


def test_generate_omni_hero_clip_is_blocked_even_with_quota_evidence(monkeypatch, tmp_path):
    _attest_quota(monkeypatch, "GEMINI_OMNI", ai_media_studio.OMNI_VIDEO_MODEL)

    class ForbiddenClient:
        @property
        def files(self):
            raise AssertionError("Paid Omni client must never be touched in $0 mode.")

        @property
        def interactions(self):
            raise AssertionError("Paid Omni client must never be touched in $0 mode.")

    with pytest.raises(Exception, match="בתשלום בלבד"):
        ai_media_studio.generate_omni_hero_clip(
            prompt="Cute sky-blue friend waves warmly in a sunny meadow",
            output_path=tmp_path / "hero.mp4",
            client=ForbiddenClient(),
        )
    assert not (tmp_path / "hero.mp4").exists()


def test_ai_media_readiness_never_enables_paid_models(monkeypatch):
    monkeypatch.setenv("ENABLE_LYRIA_MUSIC", "true")
    monkeypatch.setenv("ENABLE_OMNI_HERO_SHOTS", "true")
    readiness = ai_media_studio.get_ai_media_readiness()
    assert readiness["lyria_enabled"] is False
    assert readiness["omni_hero_enabled"] is False
    assert readiness["paid_models_blocked"] is True
    assert readiness["quota_status"]["image"]["provider_prefix"] == "POLLINATIONS_IMAGE"
    assert readiness["quota_status"]["lyria"]["blocked_paid_model"] is True
    assert readiness["quota_status"]["omni"]["blocked_paid_model"] is True


def test_studio_tts_quality_uses_only_the_selected_model(monkeypatch):
    monkeypatch.delenv("GEMINI_TTS_MODEL", raising=False)
    monkeypatch.setenv("GEMINI_TTS_QUALITY", "studio")
    candidates = pipeline._build_tts_model_candidates()
    assert candidates == ["gemini-3.8-flash-tts"]


def test_studio_ui_renders_broadcast_ai_and_invideo_card(monkeypatch):
    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    resp = client.get("/", auth=("admin", "test-password-123"))
    assert resp.status_code == 200
    assert "Broadcast AI Studio" in resp.text
    assert "https://invideo.io/@workspace-795584/1080p/tree/main/seq-1.1" in resp.text
    for toggle_id in ("studio_mastering", "studio_tts_quality", "use_lyria_music", "use_omni_hero_shots"):
        assert f'id="{toggle_id}"' in resp.text
    for studio_id in ("smartLaunchBtn", "advancedSettingsAccordion", "launchSummaryBar", "openConnectionsQuickBtn"):
        assert f'id="{studio_id}"' in resp.text

    # Character master avatar endpoint requires Basic Auth and serves JPEG
    assert client.get("/api/assets/character-master").status_code == 401
    img_resp = client.get("/api/assets/character-master", auth=("admin", "test-password-123"))
    assert img_resp.status_code == 200
    assert img_resp.headers["content-type"] == "image/jpeg"


def test_github_dispatch_is_blocked_without_verified_free_runner_quota(monkeypatch):
    import requests as _requests

    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    monkeypatch.setenv("GITHUB_ACTIONS_TOKEN", "ghp_fake_token")
    monkeypatch.delenv("MEDIA_FREE_QUOTA_EVIDENCE_JSON", raising=False)

    def must_not_dispatch(*args, **kwargs):
        raise AssertionError("GitHub Actions must not be dispatched without free quota proof.")

    monkeypatch.setattr(_requests, "post", must_not_dispatch)
    response = client.post(
        "/api/github/dispatch-episode",
        auth=("admin", "test-password-123"),
        json={"topic": "בדיקת עלות", "github_engine": "remotion"},
    )
    assert response.status_code == 503


def test_apply_broadcast_mastering_produces_valid_h264_aac_mp4(tmp_path):
    import json
    import subprocess

    ffmpeg_bin = pipeline.resolve_binary("ffmpeg")
    ffprobe_bin = pipeline.resolve_binary("ffprobe")
    raw_mp4 = tmp_path / "raw.mp4"
    mastered_mp4 = tmp_path / "mastered.mp4"

    # Build a 1.5s test video with tone audio via FFmpeg
    subprocess.run(
        [
            ffmpeg_bin,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=0x264653:s=640x360:r=24:d=1.5",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=44100:duration=1.5",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(raw_mp4),
        ],
        check=True,
        capture_output=True,
    )

    out = pipeline.apply_broadcast_mastering(raw_mp4, mastered_mp4)
    assert out == mastered_mp4 and mastered_mp4.is_file() and mastered_mp4.stat().st_size > 1000

    probe = subprocess.run(
        [
            ffprobe_bin,
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,codec_name",
            "-of",
            "json",
            str(mastered_mp4),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    streams = {s["codec_type"]: s["codec_name"] for s in json.loads(probe.stdout)["streams"]}
    assert streams["video"] == "h264"
    assert streams["audio"] == "aac"


def test_github_dispatch_forwards_per_episode_studio_toggles(monkeypatch):
    import json
    from datetime import datetime, timezone
    import requests as _requests

    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    monkeypatch.setenv("GITHUB_ACTIONS_TOKEN", "ghp_fake_token")
    monkeypatch.setenv(
        "MEDIA_FREE_QUOTA_EVIDENCE_JSON",
        json.dumps({
            "GITHUB_ACTIONS": {
                "verified": True,
                "remaining_units": 100,
                "cost_usd": 0,
                "checked_at": datetime.now(timezone.utc).isoformat(),
                "source": "https://github.com/settings/billing",
                "models": ["github-hosted-runners"],
            }
        }),
    )
    captured: dict = {}

    class FakeResp:
        status_code = 204
        text = ""

    def fake_post(url, **kwargs):
        captured["url"] = url
        captured["json"] = kwargs.get("json")
        return FakeResp()

    monkeypatch.setattr(_requests, "post", fake_post)
    resp = client.post(
        "/api/github/dispatch-episode",
        auth=("admin", "test-password-123"),
        json={
            "topic": "החבר הקטן ופחד החושך",
            "github_engine": "remotion",
            "duration_minutes": 4,
            "studio_mastering": True,
            "studio_tts_quality": True,
            "use_lyria_music": True,
        },
    )
    assert resp.status_code == 200
    assert resp.json()["dispatched"] is True
    inputs = captured["json"]["inputs"]
    assert inputs["studio_mastering"] == "true"
    assert inputs["studio_tts_quality"] == "true"
    assert inputs["use_lyria_music"] == "false"
