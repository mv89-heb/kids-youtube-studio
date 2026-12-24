from pathlib import Path

import pytest
from PIL import Image

from app.pipeline import Scene, _create_procedural_environment_keyframe, _create_reused_scene_keyframe
from app.video_routing import (
    COGVIDEOX_PROVIDER,
    LTX_PROVIDER,
    planned_video_provider,
    resolve_video_provider,
    supports_cogvideox,
)


def test_scene_defaults_to_character_action_for_safe_backward_compatibility():
    scene = Scene(
        scene_number=1,
        narration_he="החבר הקטן מנופף לשלום.",
        image_prompt_en="Original blue creature waving in a meadow.",
    )
    assert scene.visual_role == "character_action"
    assert planned_video_provider(scene.model_dump()) == LTX_PROVIDER


def test_environment_broll_is_planned_for_cogvideox():
    assert planned_video_provider({"visual_role": "environment_broll"}) == COGVIDEOX_PROVIDER


def test_cogvideox_hardware_gate_requires_ampere_or_newer_even_with_int8():
    # Kaggle T4 is Turing (7.5); INT8 weights do not change its architecture.
    assert not supports_cogvideox("Tesla T4", (7, 5), 15.0, quantization="int8")
    assert not supports_cogvideox("Tesla T4", (7, 5), 15.0, quantization="none")
    assert supports_cogvideox("NVIDIA L4", (8, 9), 22.0)
    assert not supports_cogvideox("Tesla P100", (6, 0), 16.0)
    assert not supports_cogvideox("NVIDIA L4", (8, 9), 8.0)


def test_hybrid_routes_t4_to_ltx_and_ampere_environment_cutaways_to_cogvideox():
    t4 = {"device_name": "Tesla T4", "compute_capability": (7, 5), "total_memory_gb": 15.0}
    l4 = {"device_name": "NVIDIA L4", "compute_capability": (8, 9), "total_memory_gb": 22.0}
    assert resolve_video_provider(
        {"visual_role": "environment_broll"}, "hybrid", **t4
    ) == LTX_PROVIDER
    assert resolve_video_provider(
        {"visual_role": "environment_broll"}, "hybrid", **l4
    ) == COGVIDEOX_PROVIDER
    assert resolve_video_provider(
        {"visual_role": "character_action"}, "hybrid", **l4
    ) == LTX_PROVIDER


def test_requested_cogvideox_downgrades_to_ltx_on_unsupported_gpu():
    assert resolve_video_provider(
        {"visual_role": "environment_broll"},
        "cogvideox",
        "Tesla P100",
        (6, 0),
        16.0,
    ) == LTX_PROVIDER


def test_ltx_engine_never_routes_to_cogvideox_even_on_supported_gpu():
    assert resolve_video_provider(
        {"visual_role": "environment_broll"},
        "ltx",
        "NVIDIA A100",
        (8, 0),
        40.0,
    ) == LTX_PROVIDER


def test_requested_cogvideox_downgrades_to_ltx_on_kaggle_t4():
    # The exact Kaggle free-GPU case: explicit cogvideox request, T4 (Turing
    # 7.5, ~15GB usable) must still land on LTX, with or without INT8.
    for quantization in ("int8", "none"):
        assert resolve_video_provider(
            {"visual_role": "environment_broll"},
            "cogvideox",
            "Tesla T4",
            (7, 5),
            15.0,
            quantization=quantization,
        ) == LTX_PROVIDER
    assert not supports_cogvideox("NVIDIA T4", (7, 5), 16.0, quantization="int8")


def test_cogvideox_gate_boundaries_and_fail_closed_inputs():
    import math

    # Exactly at the 14GB floor on Ampere passes; just below it does not.
    assert supports_cogvideox("NVIDIA L4", (8, 9), 14.0)
    assert not supports_cogvideox("NVIDIA L4", (8, 9), 13.9)
    # Ampere-class names Kaggle/other hosts may report.
    assert supports_cogvideox("NVIDIA A10G", (8, 6), 22.0)
    assert supports_cogvideox("NVIDIA GeForce RTX 4090", (8, 9), 24.0)
    # Turing RTX and Pascal stay blocked despite the "rtx"/VRAM signals.
    assert not supports_cogvideox("NVIDIA GeForce RTX 2080 Ti", (7, 5), 22.0)
    # Unknown or corrupt readings fail closed instead of passing the gate.
    assert not supports_cogvideox("NVIDIA L4", (8, 9), math.nan)
    assert not supports_cogvideox("NVIDIA L4", (8, 9), math.inf)
    assert not supports_cogvideox("NVIDIA L4", (), 22.0)
    assert not supports_cogvideox("", (8, 9), 22.0)


def test_unknown_engine_is_rejected():
    with pytest.raises(ValueError, match="Unsupported KAGGLE_VIDEO_ENGINE"):
        resolve_video_provider({}, "unknown", "Tesla T4", (7, 5), 15.0)


def test_master_keyframe_reuse_creates_scene_specific_16_9_jpeg(tmp_path: Path):
    master = tmp_path / "master.jpg"
    output = tmp_path / "scene.jpg"
    Image.new("RGB", (1280, 720), (130, 190, 220)).save(master, format="JPEG")

    result = _create_reused_scene_keyframe(master, output, scene_number=3, setting_time="sunset")

    assert result == output
    assert output.is_file()
    with Image.open(output) as rendered:
        assert rendered.size == (1280, 720)
        assert rendered.format == "JPEG"


def test_procedural_environment_keyframe_is_character_free_and_16_9(tmp_path: Path):
    output = tmp_path / "environment.jpg"
    result = _create_procedural_environment_keyframe(
        output_path=output,
        scene_number=6,
        setting_time="night",
        image_prompt_en="Moonlit meadow with stars and fireflies, no characters.",
    )

    assert result == output
    assert output.is_file()
    with Image.open(output) as rendered:
        assert rendered.size == (1280, 720)
        assert rendered.format == "JPEG"
        assert len(rendered.getcolors(maxcolors=1_000_000) or []) > 20
