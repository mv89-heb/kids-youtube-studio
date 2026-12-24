import json
from pathlib import Path

import pytest

from app.main import GenerateRequest
from app.rights import publication_rights_readiness
from app.youtube_uploader import upload_video_to_youtube


def test_auto_upload_defaults_false():
    assert GenerateRequest(topic="נושא בדיקה").auto_upload is False


def test_upload_blocked_when_env_disabled(monkeypatch, tmp_path):
    monkeypatch.delenv("AUTO_UPLOAD_ENABLED", raising=False)
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    with pytest.raises(RuntimeError, match="AUTO_UPLOAD_ENABLED"):
        upload_video_to_youtube(video, "t", "d", [])


def _manifest(tmp_path, assets):
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps({
        "approved_for_publication": True,
        "approved_by": "owner",
        "reviewed_at": "2026-12-24",
        "assets": assets,
    }), encoding="utf-8")
    return path


BASE = [
    {"type": "image_generation", "provider": "P", "license": "L",
     "commercial_use_confirmed": True, "evidence_url": "https://example.com/a"},
    {"type": "voice", "provider": "V", "license": "L",
     "commercial_use_confirmed": True, "evidence_url": "https://example.com/b"},
]


def test_publication_blocked_without_video_generation_evidence(monkeypatch, tmp_path):
    monkeypatch.setenv("CONTENT_RIGHTS_MANIFEST_PATH", str(_manifest(tmp_path, BASE)))
    result = publication_rights_readiness(video_model="LTX-Video 0.9.5")
    assert result["ready"] is False
    assert any("video_generation" in r for r in result["reasons"])


def test_publication_allowed_with_video_generation_evidence(monkeypatch, tmp_path):
    assets = BASE + [{
        "type": "video_generation", "model": "LTX-Video 0.9.5", "provider": "Lightricks",
        "license": "Open RAIL-M", "commercial_use_confirmed": True,
        "evidence_url": "https://example.com/ltx",
    }]
    monkeypatch.setenv("CONTENT_RIGHTS_MANIFEST_PATH", str(_manifest(tmp_path, assets)))
    assert publication_rights_readiness(video_model="LTX-Video 0.9.5")["ready"] is True
