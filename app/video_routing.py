"""Cost-safe routing between open-weight video engines.

The hybrid policy uses CogVideoX only for environment-only cutaways and LTX
for character shots that need an image reference. Runtime hardware checks can
downgrade CogVideoX to LTX without calling any paid service.
"""
from __future__ import annotations

import math
from typing import Mapping, Sequence

LTX_PROVIDER = "ltx-i2v-0.9.5"
COGVIDEOX_PROVIDER = "cogvideox-2b"
VIDEO_ENGINES = ("hybrid", "ltx", "cogvideox")


def planned_video_provider(scene: Mapping[str, object]) -> str:
    """Choose the intended model from the semantic role of a storyboard scene."""
    return (
        COGVIDEOX_PROVIDER
        if scene.get("visual_role") == "environment_broll"
        else LTX_PROVIDER
    )


def supports_cogvideox(
    device_name: str,
    compute_capability: Sequence[int],
    total_memory_gb: float,
    quantization: str = "int8",
) -> bool:
    """Conservative Kaggle GPU gate for CogVideoX-2B Diffusers inference."""
    name = (device_name or "").lower()
    # Unknown/non-finite VRAM must fail closed: NaN comparisons are False, so
    # a bare "< 14.0" check would wave a NaN reading through the gate.
    if not math.isfinite(total_memory_gb) or total_memory_gb < 14.0:
        return False
    # CogVideoX-2B's published low-memory guidance targets Ampere and newer.
    # Kaggle's common T4 is Turing (compute capability 7.5): INT8 support alone
    # does not make it an Ampere GPU, so keep it on the tested LTX fallback path.
    try:
        major = int(compute_capability[0]) if compute_capability else 0
    except (TypeError, ValueError):
        return False
    return major >= 8 and any(token in name for token in ("l4", "a10", "a100", "h100", "rtx"))


def resolve_video_provider(
    scene: Mapping[str, object],
    engine: str,
    device_name: str,
    compute_capability: Sequence[int],
    total_memory_gb: float,
    quantization: str = "int8",
) -> str:
    """Resolve a requested engine to an available local model; never uses paid APIs."""
    selected = (engine or "hybrid").strip().lower()
    if selected not in VIDEO_ENGINES:
        raise ValueError(f"Unsupported KAGGLE_VIDEO_ENGINE: {selected}")

    cogvideo_ready = supports_cogvideox(
        device_name=device_name,
        compute_capability=compute_capability,
        total_memory_gb=total_memory_gb,
        quantization=quantization,
    )
    if selected == "ltx":
        return LTX_PROVIDER
    if selected == "cogvideox":
        return COGVIDEOX_PROVIDER if cogvideo_ready else LTX_PROVIDER
    if planned_video_provider(scene) == COGVIDEOX_PROVIDER and cogvideo_ready:
        return COGVIDEOX_PROVIDER
    return LTX_PROVIDER
