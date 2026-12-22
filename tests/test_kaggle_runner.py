from pathlib import Path

import pytest

from scripts.run_kaggle_episode import validate_animated_scene_outputs


def test_animation_outputs_require_every_expected_scene(tmp_path: Path):
    clips = {}
    for scene_number in (1, 2, 3):
        clip = tmp_path / f"scene_{scene_number:03d}.mp4"
        clip.write_bytes(b"mp4")
        clips[scene_number] = clip

    validate_animated_scene_outputs(clips, {1, 2, 3})


def test_animation_outputs_reject_missing_scene_instead_of_static_fallback(tmp_path: Path):
    clip = tmp_path / "scene_001.mp4"
    clip.write_bytes(b"mp4")

    with pytest.raises(RuntimeError, match=r"missing scenes: \[2\]"):
        validate_animated_scene_outputs({1: clip}, {1, 2})


def test_animation_outputs_reject_empty_or_missing_mp4(tmp_path: Path):
    empty = tmp_path / "scene_001.mp4"
    empty.write_bytes(b"")

    with pytest.raises(RuntimeError, match=r"empty or missing MP4 files: \[1\]"):
        validate_animated_scene_outputs({1: empty}, {1})


def test_animation_outputs_reject_unexpected_scene(tmp_path: Path):
    clip = tmp_path / "scene_002.mp4"
    clip.write_bytes(b"mp4")

    with pytest.raises(RuntimeError, match=r"unexpected scenes: \[2\]"):
        validate_animated_scene_outputs({2: clip}, {1})


def test_animation_outputs_reject_empty_storyboard():
    with pytest.raises(RuntimeError, match="storyboard contains no scenes"):
        validate_animated_scene_outputs({}, set())


def test_upload_gate_requires_explicit_environment_opt_in(monkeypatch):
    from scripts.run_kaggle_episode import require_upload_enabled

    monkeypatch.delenv("AUTO_UPLOAD_ENABLED", raising=False)
    with pytest.raises(RuntimeError, match="AUTO_UPLOAD_ENABLED"):
        require_upload_enabled()

    monkeypatch.setenv("AUTO_UPLOAD_ENABLED", "false")
    with pytest.raises(RuntimeError, match="AUTO_UPLOAD_ENABLED"):
        require_upload_enabled()

    monkeypatch.setenv("AUTO_UPLOAD_ENABLED", "true")
    require_upload_enabled()
