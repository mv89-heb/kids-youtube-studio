"""Cost-safe routing between open-weight video engines.

The hybrid policy uses CogVideoX only for environment-only cutaways and LTX
for character shots that need an image reference. Runtime hardware checks can
downgrade CogVideoX to LTX without calling any paid service.
"""
from __future__ import annotations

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
    if total_memory_gb < 14.0:
        return False
    # T4 is allowed only with INT8 weights; Pascal/P100 and older cards are excluded.
    if "t4" in name:
        return (quantization or "").lower() in ("int8", "qint8")
    major = int(compute_capability[0]) if compute_capability else 0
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
