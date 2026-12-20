"""Deterministic timing helpers for the 2D television renderer."""

from dataclasses import dataclass
import math


def smoothstep(value: float) -> float:
    x = max(0.0, min(1.0, value))
    return x * x * (3.0 - 2.0 * x)


def action_envelope(elapsed: float, duration: float) -> tuple[float, float]:
    """Return anticipation and main pose weights for a single gesture."""
    duration = max(0.30, duration)
    t = max(0.0, min(elapsed, duration))
    prep = min(0.20, duration * 0.22)
    attack = min(0.28, duration * 0.28)
    release = min(0.35, duration * 0.25)
    anticipation = 1.0 - smoothstep(abs(t - prep * 0.5) / (prep * 0.5))
    pose = smoothstep((t - prep) / attack) * (1.0 - smoothstep((t - duration + release) / release))
    return anticipation, pose


@dataclass(frozen=True)
class Camera:
    zoom: float
    x: float
    y: float


def blend_camera(previous: Camera, target: Camera, elapsed: float, duration: float = 0.30) -> Camera:
    """Ease the camera toward a new composition without a one-frame jump."""
    w = smoothstep(elapsed / max(0.01, duration))
    return Camera(
        previous.zoom + (target.zoom - previous.zoom) * w,
        previous.x + (target.x - previous.x) * w,
        previous.y + (target.y - previous.y) * w,
    )


def blink_level(seconds: float, character_index: int = 0) -> int:
    """Stagger short blinks, with an occasional double blink."""
    t = max(0.0, seconds) + character_index * 0.83
    cycle = int(t // 3.1)
    phase = t - cycle * 3.1
    center = 1.3 + 0.65 * math.sin(cycle * 2.17 + character_index)
    distance = abs(phase - center)
    if cycle % 4 == 2:
        distance = min(distance, abs(phase - center - 0.23))
    return 2 if distance < 0.035 else 1 if distance < 0.085 else 0
