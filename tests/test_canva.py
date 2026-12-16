"""Tests for Canva Connect API integration and security boundaries."""

from __future__ import annotations

import io
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
from PIL import Image

from app import canva_client, main

client = TestClient(main.app)


def _make_sample_jpg(path: Path) -> Path:
    img = Image.new("RGB", (640, 360), color=(45, 72, 128))
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    path.write_bytes(buf.getvalue())
    return path


def test_canva_routes_require_studio_auth(monkeypatch):
    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")

    assert client.get("/api/canva-status").status_code == 401
    assert client.post("/api/canva/export-job/abcdef123456").status_code == 401


def test_canva_status_reports_unconfigured_cleanly(monkeypatch):
    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    for key in (
        "CANVA_ACCESS_TOKEN",
        "CANVA_CLIENT_ID",
        "CANVA_CLIENT_SECRET",
        "CANVA_REFRESH_TOKEN",
        "CANVA_THUMBNAIL_TEMPLATE_ID",
    ):
        monkeypatch.delenv(key, raising=False)

    resp = client.get("/api/canva-status", auth=("admin", "test-password-123"))
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert body["configured"] is False
    assert body["brand_links"]["folder_url"] == "https://www.canva.com/folder/FAHd4jThmE0"


def test_studio_ui_renders_canva_card_and_links(monkeypatch):
    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")

    resp = client.get("/", auth=("admin", "test-password-123"))
    assert resp.status_code == 200
    assert "Canva Studio" in resp.text
    assert "use_canva_thumbnail" in resp.text
    assert "https://www.canva.com/folder/FAHd4jThmE0" in resp.text


def test_export_job_to_canva_endpoint_returns_edit_url(monkeypatch, tmp_path):
    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "test-password-123")
    thumb = _make_sample_jpg(tmp_path / "thumb.jpg")
    monkeypatch.setattr(main, "_THUMB_EXPORTS", {"abcdef123456": thumb})
    monkeypatch.setattr(
        main,
        "export_thumbnail_to_canva_design",
        lambda path, title_he: {
            "design_id": "DA_TEST_123",
            "asset_id": "MA_TEST_456",
            "edit_url": "https://www.canva.com/design/DA_TEST_123/edit",
            "view_url": "https://www.canva.com/design/DA_TEST_123/view",
        },
    )

    resp = client.post("/api/canva/export-job/abcdef123456", auth=("admin", "test-password-123"))
    assert resp.status_code == 200
    data = resp.json()
    assert data["design_id"] == "DA_TEST_123"
    assert data["edit_url"] == "https://www.canva.com/design/DA_TEST_123/edit"


def test_generate_thumbnail_via_canva_autofill_pipeline(monkeypatch, tmp_path):
    monkeypatch.setenv("CANVA_ACCESS_TOKEN", "fake-token")
    monkeypatch.setenv("CANVA_THUMBNAIL_TEMPLATE_ID", "EAG_TEMPLATE_01")

    src_img = _make_sample_jpg(tmp_path / "scene1.jpg")
    out_img = tmp_path / "out_thumb.jpg"

    exported_bytes = io.BytesIO()
    Image.new("RGB", (1280, 720), color=(20, 30, 60)).save(exported_bytes, format="JPEG")
    jpg_bytes = exported_bytes.getvalue()

    class FakeResp:
        def __init__(self, payload=None, content=b""):
            self._payload = payload or {}
            self.content = content

        def raise_for_status(self):
            return None

        def json(self):
            return self._payload

    def fake_get(url, **kwargs):
        if "/brand-templates/" in url:
            return FakeResp({"dataset": {"hero_image": {"type": "image"}, "episode_title": {"type": "text"}}})
        if "/asset-uploads/" in url:
            return FakeResp({"job": {"status": "success", "asset": {"id": "MA_123"}}})
        if "/autofills/" in url:
            return FakeResp({"job": {"status": "success", "result": {"design": {"id": "DA_999"}}}})
        if "/exports/" in url:
            return FakeResp({"job": {"status": "success", "urls": ["https://export.example.test/thumb.jpg"]}})
        if url == "https://export.example.test/thumb.jpg":
            return FakeResp(content=jpg_bytes)
        raise AssertionError(f"Unexpected GET {url}")

    def fake_post(url, **kwargs):
        if url.endswith("/asset-uploads"):
            return FakeResp({"job": {"id": "job-up"}})
        if url.endswith("/autofills"):
            return FakeResp({"job": {"id": "job-af"}})
        if url.endswith("/exports"):
            return FakeResp({"job": {"id": "job-ex"}})
        raise AssertionError(f"Unexpected POST {url}")

    monkeypatch.setattr(canva_client.requests, "get", fake_get)
    monkeypatch.setattr(canva_client.requests, "post", fake_post)

    saved = canva_client.generate_thumbnail_via_canva(
        scene_image_path=src_img,
        title_he="החבר הקטן ופחד החושך",
        output_path=out_img,
    )
    assert saved == out_img and out_img.is_file()
    with Image.open(out_img) as im:
        assert im.size == (1280, 720)
