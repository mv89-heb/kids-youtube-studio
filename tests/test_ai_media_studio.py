"""Tests for Lyria 3.5 music, Gemini Omni 1.2 Flash Hero Shots, Flash TTS studio mode, and invideo links."""

from __future__ import annotations

import base64
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app import ai_media_studio, main, pipeline

client = TestClient(main.app)


def test_generate_lyria_music_writes_audio_file(tmp_path):
    fake_mp3 = b"ID3-FAKE-LYRIA-AUDIO-BYTES"
    called: dict = {}

    class FakeClient:
        def __init__(self):
            self.interactions = self

        def create(self, **kwargs):
            called.update(kwargs)
            return SimpleNamespace(
                output_audio=SimpleNamespace(
                    data=base64.b64encode(fake_mp3).decode("ascii"),
                    mime_type="audio/mpeg",
                )
            )

    out = tmp_path / "song.mp3"
    saved = ai_media_studio.generate_lyria_music(out, mood="bedtime", client=FakeClient())
    assert saved == out
    assert out.read_bytes() == fake_mp3
    assert called["model"] == "lyria-3.5"
    assert called["response_format"]["type"] == "audio"


def test_generate_omni_hero_clip_uses_natural_language_binding_without_deprecated_tags(tmp_path):
    fake_mp4 = b"\x00\x00\x00\x18ftypmp42FAKEVIDEO"
    first_frame = tmp_path / "start.jpg"
    ref_img = tmp_path / "char.jpg"
    first_frame.write_bytes(b"jpg-start")
    ref_img.write_bytes(b"jpg-ref")
    captured: dict = {}

    class FakeFiles:
        def upload(self, file: str):
            return SimpleNamespace(name=f"files/{Path(file).stem}", uri=f"https://files.example/{Path(file).name}", state="ACTIVE", mime_type="image/jpeg")

        def get(self, name: str):
            return SimpleNamespace(name=name, uri=f"https://files.example/{name}", state="ACTIVE", mime_type="image/jpeg")

    class FakeClient:
        def __init__(self):
            self.files = FakeFiles()
            self.interactions = self

        def create(self, **kwargs):
            captured.update(kwargs)
            return SimpleNamespace(
                output_video=SimpleNamespace(data=base64.b64encode(fake_mp4).decode("ascii"))
            )

    out = tmp_path / "hero.mp4"
    saved = ai_media_studio.generate_omni_hero_clip(
        prompt="Cute sky-blue friend waves warmly in a sunny meadow",
        output_path=out,
        first_frame_path=first_frame,
        reference_image_paths=[ref_img],
        duration_seconds=5,
        resolution="1080p",
        client=FakeClient(),
    )
    assert saved == out
    assert out.read_bytes() == fake_mp4
    assert captured["model"] == "gemini-omni-1.2-flash"
    text_block = [b["text"] for b in captured["input"] if b["type"] == "text"][0]
    assert "<FIRST_FRAME>" not in text_block
    assert "<IMAGE_REF" not in text_block
    assert "starting frame" in text_block.lower()
    assert captured["generation_config"]["video_config"]["resolution"] == "1080p"


def test_studio_tts_quality_prefers_flash_tts_with_lite_fallback(monkeypatch):
    monkeypatch.delenv("GEMINI_TTS_MODEL", raising=False)
    monkeypatch.setenv("GEMINI_TTS_QUALITY", "studio")
    candidates = pipeline._build_tts_model_candidates()
    assert candidates[0] == "gemini-3.8-flash-tts"
    assert "gemini-3.8-flash-lite-tts" in candidates


def test_studio_ui_renders_broadcast_ai_and_invideo_card(monkeypatch):
    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    resp = client.get("/", auth=("admin", "test-password-123"))
    assert resp.status_code == 200
    assert "Broadcast AI Studio" in resp.text
    assert "https://invideo.io/@workspace-795584/1080p/tree/main/seq-1.1" in resp.text
