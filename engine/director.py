"""Gemini Structured-Output Director: generates unified `episode.json` for the Remotion 2D engine."""

from __future__ import annotations

import argparse
import json
import logging
import sys
import uuid
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.pipeline import (
    _build_text_model_candidates,
    _create_genai_client,
    _is_model_permission_or_unavailable_error,
)
from app.provider_entitlements import require_free_quota

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
logger = logging.getLogger("remotion_director")

TimeOfDay = Literal["sunrise", "day", "sunset", "night"]
WeatherType = Literal["clear", "windy_light", "rain", "snow", "autumn_leaves"]
ParticleKind = Literal["fireflies", "drifting_dust", "rain", "snow", "leaves"]
BackgroundKind = Literal["bedroom_window", "meadow_hill", "cozy_living_room", "garden_path"]
CharacterAction = Literal["idle", "walk", "wave", "talk", "jump", "celebrate", "sleep", "yawn", "point", "reach", "breathe", "inspect", "sit"]
CharacterEmotion = Literal["happy", "calm", "curious", "excited", "surprised", "sleepy", "sad"]


class NumericRange(BaseModel):
    from_: float = Field(alias="from", default=15.0)
    to: float = Field(default=-10.0)

    model_config = {"populate_by_name": True}


class TimeOfDayRange(BaseModel):
    from_: TimeOfDay = Field(alias="from", default="day")
    to: TimeOfDay = Field(default="day")

    model_config = {"populate_by_name": True}


class SceneCamera(BaseModel):
    zoom_from: float = Field(default=1.0, ge=0.95, le=1.35)
    zoom_to: float = Field(default=1.08, ge=0.95, le=1.35)
    focus_x: float = Field(default=0.5, ge=0.15, le=0.85)


class SceneEnvironment(BaseModel):
    time_of_day: TimeOfDayRange
    weather: WeatherType = Field(default="clear")
    wind_strength: float = Field(default=0.35, ge=0.0, le=1.0)
    sun_angle: NumericRange
    indoor_lamp: NumericRange
    ambient_particles: list[ParticleKind] = Field(default_factory=list)


class DialogueLine(BaseModel):
    speaker: Literal["numi", "mom", "dad", "friend", "narrator"] = Field(default="numi")
    voice: Literal["Sulafat", "Vindemiatrix", "Achird", "Leda"] = Field(default="Leda")
    text: str = Field(description="Natural warm Hebrew line (6 to 18 words) with partial niqqud for ambiguous words.")
    emotion: CharacterEmotion = Field(default="calm")
    action: CharacterAction = Field(default="talk")
    from_x: float = Field(default=0.42, ge=0.18, le=0.82)
    to_x: float = Field(default=0.50, ge=0.18, le=0.82)
    sfx: str = Field(default="none")
    duration_ms: int = Field(default=3800, ge=1000, le=12000)


class StoryObject(BaseModel):
    """A visible story object and its timed change in the scene."""
    kind: Literal["none", "blocks", "ball", "book", "plant", "cup", "puzzle"] = "none"
    motion: Literal["still", "place", "fall", "build", "roll", "open", "close", "water"] = "still"
    state_from: Literal["resting", "stacked", "scattered", "closed", "open"] = "resting"
    state_to: Literal["resting", "stacked", "scattered", "closed", "open"] = "resting"
    x: float = Field(default=0.58, ge=0.20, le=0.80)
    start: float = Field(default=0.20, ge=0, le=1, description="Fraction of scene when visible action begins.")
    end: float = Field(default=0.60, ge=0, le=1, description="Fraction of scene when visible action ends.")


class EpisodeSceneSpec(BaseModel):
    scene_id: str = Field(default="sc_01")
    background: BackgroundKind = Field(default="bedroom_window")
    camera: SceneCamera
    environment: SceneEnvironment
    dialogues: list[DialogueLine] = Field(min_length=1, max_length=3)
    story_object: StoryObject = Field(default_factory=StoryObject)


class EpisodePlan(BaseModel):
    title: str = Field(description="Engaging Hebrew episode title starring החבר הקטן from עולם הקטנטנים (max 85 chars).")
    youtube_description: str = Field(description="Warm Hebrew YouTube description for parents and kids.")
    tags: list[str] = Field(default_factory=list)
    scenes: list[EpisodeSceneSpec] = Field(min_length=2, max_length=24)


_STRIPPED_SCHEMA_KEYS = frozenset(
    {
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "minItems",
        "maxItems",
        "minLength",
        "maxLength",
        "default",
        "title",
    }
)


def _strip_heavy_schema_constraints(node: object) -> object:
    """Remove schema annotations and bounds while preserving property names."""
    if isinstance(node, dict):
        result = {}
        named_schemas = {"properties", "$defs", "definitions", "patternProperties", "dependentSchemas"}
        for key, value in node.items():
            if key in _STRIPPED_SCHEMA_KEYS:
                continue
            if key in named_schemas and isinstance(value, dict):
                # These keys are user-defined names, including names like `title`.
                result[key] = {name: _strip_heavy_schema_constraints(schema)
                               for name, schema in value.items()}
            else:
                result[key] = _strip_heavy_schema_constraints(value)
        return result
    if isinstance(node, list):
        return [_strip_heavy_schema_constraints(item) for item in node]
    return node


def build_gemini_episode_schema() -> dict:
    """Return a compact JSON schema safe for Gemini Structured Output serving."""
    schema = _strip_heavy_schema_constraints(EpisodePlan.model_json_schema())
    # Keep old episode files readable while requiring the director to plan a visible object.
    scene_schema = schema.get("$defs", {}).get("EpisodeSceneSpec", {})
    if "story_object" in scene_schema.get("properties", {}):
        required = scene_schema.setdefault("required", [])
        if "story_object" not in required:
            required.append("story_object")
    return schema


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(val)))


def generate_episode_json(
    topic: str,
    scene_count: int = 8,
    render_mode: Literal["preview", "production"] = "preview",
    show_subtitles: bool = False,
) -> dict:
    """Call Gemini Structured Output to produce a complete Remotion `episode.json`."""
    client = _create_genai_client()
    if client is None:
        raise RuntimeError("GEMINI_API_KEY is not configured.")

    prompt = (
        "אתה במאי אנימציה רגועה (Low-Stimulation) לסדרת ילדים מקורית בעברית בכיכובו של 'החבר הקטן' מהסדרה 'עולם הקטנטנים'.\n"
        f"נושא הפרק: {topic}\n"
        f"מספר סצנות מדויק: {scene_count}\n\n"
        "דרישות מחייבות:\n"
        "1. כתוב סיפור רציף, חם, חינוכי ומרגיע עם 1 עד 2 שורות דיאלוג קצרות בכל סצנה (6–16 מילים לשורה, עם ניקוד חלקי למילים דו-משמעיות).\n"
        "2. חלק קולות Gemini 3.8 TTS בין הדמויות: numi -> Leda, mom -> Sulafat, dad -> Achird, friend -> Vindemiatrix.\n"
        "3. עצב עולם חי לכל סצנה: בחר background מתאים (`bedroom_window`, `meadow_hill`, `cozy_living_room`, `garden_path`), "
        "מעבר שעות טבעי (`time_of_day`), זווית שמש (`sun_angle`), עוצמת רוח (`wind_strength`), מנורת לילה (`indoor_lamp` עולה בשקיעה/לילה), "
        "וחלקיקי אווירה עדינים (`fireflies`, `drifting_dust`, `rain`, `snow`, `leaves`).\n"
        "4. התאם לכל שורה `action` (`idle`, `walk`, `wave`, `talk`, `jump`, `celebrate`, `sleep`, `yawn`, `point`) ותנועת מיקום `from_x` -> `to_x`.\n"
        "5. התוכן מקורי ב-100%, רגוע, ללא הבזקים או תוכן מפחיד. החזר JSON תואם בדיוק לסכמה."
        "\n6. בכל סצנה תכנן פעולה שנראית לעין. מלא story_object בחפץ המרכזי, מצבו בתחילה ובסוף, "
        "מיקומו ותזמון הפעולה כחלק יחסי של הסצנה. מגדל קוביות צריך להיבנות, להתנדנד וליפול בפועל; "
        "בסצנה הבאה שמור את הקוביות ומצבן עד לבנייה מחדש. השתמש בחפצים המתאימים לנושא אחר. "
        "התאם את start/end לרגע שבו הפעולה מתרחשת בדיאלוג. השתמש ב-reach למגע בחפץ, "
          "ב-breathe לנשימה, ב-inspect להתבוננות וב-sit לישיבה רק כשהסיפור מציין ישיבה. "
          "כשדמות הולכת, הגדר from_x ו-to_x שונים בכיוון ההליכה. "
          "שמור על הדמויות והחפצים בין סצנות. "
        "בחר תקריב עדין ברגע גילוי ותמונה רחבה לפעולה הדורשת מקום. קצר דיבור חוזר."
        "\n7. חוק ה-5 שניות הראשונות (Hook): בסצנה הראשונה (sc_01) פתח מיד בשאלה ישירה וחמה לילדים או בגילוי מסקרן "
        "(לדוגמה: 'היי חברים! ראיתם מה מסתתר ליד החלון?') כדי לתפוס תשומת לב מהשנייה הראשונה."
    )

    candidates = _build_text_model_candidates()
    interaction = None
    last_exc: Exception | None = None
    schema = build_gemini_episode_schema()
    for idx, model in enumerate(candidates):
        try:
            require_free_quota("GEMINI_TEXT", model)
            interaction = client.interactions.create(
                model=model,
                input=prompt,
                timeout=150.0,
                response_format={
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": schema,
                },
            )
            break
        except Exception as exc:
            last_exc = exc
            if idx < len(candidates) - 1 and _is_model_permission_or_unavailable_error(exc):
                logger.warning("Director model %s failed (%s); falling back to %s", model, exc, candidates[idx + 1])
                continue
            raise

    if interaction is None or not getattr(interaction, "output_text", None):
        raise RuntimeError(f"Failed to generate episode plan: {last_exc}")

    raw_data = json.loads(interaction.output_text)
    for sc_raw in raw_data.get("scenes") or []:
        cam = sc_raw.get("camera") or {}
        cam["zoom_from"] = _clamp(cam.get("zoom_from", 1.0), 0.95, 1.35)
        cam["zoom_to"] = _clamp(cam.get("zoom_to", 1.08), 0.95, 1.35)
        cam["focus_x"] = _clamp(cam.get("focus_x", 0.5), 0.15, 0.85)
        sc_raw["camera"] = cam

        obj = sc_raw.get("story_object") or {}
        if obj:
            obj["x"] = _clamp(obj.get("x", 0.58), 0.20, 0.80)
            obj["start"] = _clamp(obj.get("start", 0.20), 0.0, 0.95)
            obj["end"] = max(obj["start"] + 0.05, _clamp(obj.get("end", 0.60), 0.0, 1.0))
            sc_raw["story_object"] = obj

        env = sc_raw.get("environment") or {}
        env["wind_strength"] = _clamp(env.get("wind_strength", 0.35), 0.0, 1.0)
        sc_raw["environment"] = env

        dlgs = (sc_raw.get("dialogues") or [])[:3]
        for d_raw in dlgs:
            d_raw["from_x"] = _clamp(d_raw.get("from_x", 0.42), 0.18, 0.82)
            d_raw["to_x"] = _clamp(d_raw.get("to_x", 0.50), 0.18, 0.82)
            d_raw["duration_ms"] = int(_clamp(d_raw.get("duration_ms", 3800), 1000, 12000))
        if dlgs:
            sc_raw["dialogues"] = dlgs

    plan = EpisodePlan.model_validate(raw_data)
    fps = 15 if render_mode == "preview" else 30
    resolution = {"width": 1280, "height": 720} if render_mode == "preview" else {"width": 1920, "height": 1080}

    scenes_out = []
    for idx, sc in enumerate(plan.scenes, start=1):
        sc_dict = sc.model_dump(by_alias=True)
        sc_dict["scene_id"] = f"sc_{idx:02d}"
        scenes_out.append(sc_dict)

    return {
        "episode_id": f"ep_{uuid.uuid4().hex[:8]}",
        "title": plan.title,
        "youtube_description": plan.youtube_description,
        "tags": plan.tags,
        "render_mode": render_mode,
        "fps": fps,
        "resolution": resolution,
        "show_subtitles": show_subtitles,
        "scenes": scenes_out,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate Remotion episode.json via Gemini.")
    parser.add_argument("--topic", required=True, help="Hebrew episode topic.")
    parser.add_argument("--scenes", type=int, default=8, help="Number of scenes (2-24).")
    parser.add_argument("--render-mode", choices=["preview", "production"], default="preview")
    parser.add_argument("--show-subtitles", action="store_true")
    parser.add_argument("--output", default="remotion/episode.json")
    args = parser.parse_args(argv)

    episode = generate_episode_json(
        topic=args.topic,
        scene_count=max(2, min(24, args.scenes)),
        render_mode=args.render_mode,
        show_subtitles=bool(args.show_subtitles),
    )
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(episode, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info("Wrote %s (%d scenes, mode=%s)", out_path, len(episode["scenes"]), args.render_mode)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
