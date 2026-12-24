import json
import math
from pathlib import Path
import re
import struct
import wave

from engine.audio_engine import extract_remotion_lip_sync
from engine.director import EpisodePlan, StoryObject, build_gemini_episode_schema, _strip_heavy_schema_constraints
from pydantic import ValidationError
import pytest


def test_extract_remotion_lip_sync_quantizes_closed_half_open(tmp_path):
    wav_path = tmp_path / "line.wav"
    sr = 24000
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for i in range(sr):
            # 0.0-0.33s loud, 0.33-0.66s medium, 0.66-1.0s silent
            amp = 18000 if i < sr // 3 else (5500 if i < (2 * sr) // 3 else 0)
            val = int(amp * math.sin(2 * math.pi * 320 * (i / sr)))
            frames += struct.pack("<h", val)
        wf.writeframes(bytes(frames))

    states = extract_remotion_lip_sync(wav_path, fps=15)
    assert len(states) == 15
    assert "open" in states[:5]
    assert "half" in states[5:10]
    assert states[-1] == "closed"


def test_episode_plan_schema_validates_unified_remotion_spec():
    raw = {
        "title": "החבר הקטן והשקיעה",
        "youtube_description": "פרק ערב רגוע",
        "tags": ["החבר הקטן", "עולם הקטנטנים", "ילדים"],
        "scenes": [
            {
                "scene_id": "sc_01",
                "background": "bedroom_window",
                "camera": {"zoom_from": 1.0, "zoom_to": 1.08, "focus_x": 0.5},
                "environment": {
                    "time_of_day": {"from": "sunset", "to": "night"},
                    "weather": "windy_light",
                    "wind_strength": 0.55,
                    "sun_angle": {"from": 15, "to": -15},
                    "indoor_lamp": {"from": 0.0, "to": 1.0},
                    "ambient_particles": ["fireflies", "drifting_dust"],
                },
                "dialogues": [
                    {
                        "speaker": "numi",
                        "voice": "Leda",
                        "text": "לילה טוב לשמש ולרוח העדינה.",
                        "emotion": "calm",
                        "action": "wave",
                        "from_x": 0.35,
                        "to_x": 0.5,
                        "sfx": "none",
                        "duration_ms": 3800,
                    }
                ],
            },
            {
                "scene_id": "sc_02",
                "background": "bedroom_window",
                "camera": {"zoom_from": 1.02, "zoom_to": 1.06, "focus_x": 0.5},
                "environment": {
                    "time_of_day": {"from": "night", "to": "night"},
                    "weather": "clear",
                    "wind_strength": 0.2,
                    "sun_angle": {"from": -15, "to": -20},
                    "indoor_lamp": {"from": 1.0, "to": 0.8},
                    "ambient_particles": ["fireflies"],
                },
                "dialogues": [
                    {
                        "speaker": "mom",
                        "voice": "Sulafat",
                        "text": "חלומות מתוקים, חבר קטן.",
                        "emotion": "sleepy",
                        "action": "sleep",
                        "from_x": 0.5,
                        "to_x": 0.5,
                        "sfx": "none",
                        "duration_ms": 3200,
                    }
                ],
            },
        ],
    }
    plan = EpisodePlan.model_validate(raw)
    assert len(plan.scenes) == 2
    assert plan.scenes[0].environment.time_of_day.from_ == "sunset"


def test_build_gemini_episode_schema_strips_heavy_fsm_constraints():
    schema_text = json.dumps(build_gemini_episode_schema())
    for forbidden in ("minimum", "maximum", "minItems", "maxItems", "minLength", "maxLength"):
        assert f'"{forbidden}"' not in schema_text


def test_schema_preserves_required_property_names():
    schema = build_gemini_episode_schema()
    assert "title" in schema["properties"]
    assert "title" in schema["required"]

    def check(node):
        if isinstance(node, dict):
            if "required" in node:
                assert set(node["required"]) <= set(node.get("properties", {}))
            for value in node.values():
                check(value)
        elif isinstance(node, list):
            for value in node:
                check(value)

    check(schema)
    named = _strip_heavy_schema_constraints({
        "properties": {"title": {"title": "Title", "type": "string"},
                       "minimum": {"type": "number", "minimum": 0}},
        "required": ["title", "minimum"],
    })
    assert named["properties"] == {"title": {"type": "string"}, "minimum": {"type": "number"}}


def test_remotion_literal_interpolation_ranges_increase():
    root = Path(__file__).resolve().parents[1] / "remotion" / "src"
    pattern = re.compile(r"\binterpolate\(\s*[^,]+,\s*\[([^\]]+)\]")
    for path in root.rglob("*.tsx"):
        for match in pattern.finditer(path.read_text(encoding="utf-8")):
            try:
                values = [float(v.strip()) for v in match.group(1).split(",")]
            except ValueError:
                continue
            assert all(a < b for a, b in zip(values, values[1:])), (path, values)


def test_story_objects_are_required_in_director_schema_and_validate():
    schema = build_gemini_episode_schema()
    assert "story_object" in schema["$defs"]["EpisodeSceneSpec"]["required"]
    obj = StoryObject.model_validate({"kind": "blocks", "motion": "fall",
                                      "state_from": "stacked", "state_to": "scattered",
                                      "x": 0.55, "start": 0.2, "end": 0.5})
    assert obj.kind == "blocks" and obj.motion == "fall"
    with pytest.raises(ValidationError):
        StoryObject.model_validate({"kind": "unsupported"})
    with pytest.raises(ValidationError):
        StoryObject.model_validate({"x": 1.5})
