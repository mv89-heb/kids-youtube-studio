"""Deterministic scene and segment planner for short and long-form episodes.

Planning is CPU-only and never calls a media provider or consumes generation credits.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from math import ceil


@dataclass(frozen=True)
class ScenePlan:
    scene_number: int
    segment_number: int
    start_seconds: int
    duration_seconds: int
    continuity_group: str


@dataclass(frozen=True)
class SegmentPlan:
    segment_number: int
    start_seconds: int
    duration_seconds: int
    first_scene: int
    last_scene: int


def build_episode_plan(
    duration_minutes: int,
    *,
    scene_duration_seconds: int = 10,
    segment_minutes: int = 5,
) -> dict:
    """Build a deterministic plan up to 30 minutes, split into resumable segments."""
    if not 1 <= duration_minutes <= 30:
        raise ValueError("duration_minutes must be between 1 and 30")
    if not 6 <= scene_duration_seconds <= 30:
        raise ValueError("scene_duration_seconds must be between 6 and 30")
    if not 1 <= segment_minutes <= 5:
        raise ValueError("segment_minutes must be between 1 and 5")

    total_seconds = duration_minutes * 60
    scene_count = ceil(total_seconds / scene_duration_seconds)
    segment_seconds = segment_minutes * 60
    scenes: list[ScenePlan] = []
    for index in range(scene_count):
        start = index * scene_duration_seconds
        duration = min(scene_duration_seconds, total_seconds - start)
        segment_number = (start // segment_seconds) + 1
        scenes.append(ScenePlan(
            scene_number=index + 1,
            segment_number=segment_number,
            start_seconds=start,
            duration_seconds=duration,
            continuity_group=f"segment-{segment_number:02d}",
        ))

    segments: list[SegmentPlan] = []
    segment_count = ceil(total_seconds / segment_seconds)
    for index in range(segment_count):
        start = index * segment_seconds
        end = min(total_seconds, start + segment_seconds)
        segment_scenes = [scene for scene in scenes if scene.segment_number == index + 1]
        segments.append(SegmentPlan(
            segment_number=index + 1,
            start_seconds=start,
            duration_seconds=end - start,
            first_scene=segment_scenes[0].scene_number,
            last_scene=segment_scenes[-1].scene_number,
        ))

    return {
        "duration_minutes": duration_minutes,
        "total_seconds": total_seconds,
        "scene_duration_target_seconds": scene_duration_seconds,
        "segment_duration_target_minutes": segment_minutes,
        "scene_count": len(scenes),
        "segment_count": len(segments),
        "execution_enabled": False,
        "note": "תכנון בלבד. יצירת מדיה מחייבת מכסה חינמית ורישוי מאומתים לכל מקטע.",
        "segments": [asdict(item) for item in segments],
        "scenes": [asdict(item) for item in scenes],
    }
