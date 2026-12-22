"""Core video generation pipeline for kids-youtube-studio.

Handles:
1. Hebrew kids storyboard & script generation via google-genai Structured Output.
2. Character reference + scene illustrations through one explicitly attested zero-cost provider/model.
3. Hebrew TTS narration through one explicitly attested zero-cost model; no automatic paid/model fallback.
4. Per-scene 720p/24fps zoompan clips (Render Free memory-safe) + FFmpeg concat +
   optional license-verified assets/bg_music.mp3 mix.
5. Guaranteed temporary directory cleanup (/tmp/{job_id}) inside a finally block.
"""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import io
import json
import logging
import os
import re
import random
import shutil
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Callable, Literal, Optional
from urllib.parse import quote

import requests
from google import genai
from PIL import Image, ImageDraw, ImageEnhance, ImageOps
from pydantic import BaseModel, Field

from app.ai_media_studio import STUDIO_TTS_MODEL, generate_lyria_music, generate_omni_hero_clip
from app.canva_client import generate_thumbnail_via_canva, get_canva_readiness
from app.cartoon_engine import (
    ActionType,
    CameraShotType,
    EmotionType,
    SettingTimeType,
    SpeakerId,
    TimedBeat,
    create_cartoon_tv_scene_clip,
    create_series_bumper_clip,
    generate_episode_thumbnail,
)
from app.puppet_animator import _escape_ffmpeg_filter_path, _format_ass_time, create_puppet_scene_clip
from app.cinematic_edit import bridge_clips
from app.rights import is_provider_approved_for_upload
from app.provider_entitlements import ProviderExecutionBlocked, require_free_quota
from app.video_routing import planned_video_provider
from app.series import (
    CHARACTER_ANCHOR_2D_TV_EN,
    CHARACTER_ANCHOR_EN,
    CHARACTER_LABEL_HE,
    SERIES_NAME_HE,
    get_cast_speech_style,
    get_cast_voice,
)
from app.sound_design import (
    MusicMood,
    SfxKind,
    build_scene_dialogue_audio,
    infer_episode_music_mood,
    synthesize_cartoon_music_bed,
)
from app.story_quality import age_guidance, storyboard_warnings
from app.highlight_selection import select_highlight
from app.youtube_uploader import upload_video_to_youtube

logger = logging.getLogger(__name__)

# Constants
DEFAULT_TEXT_MODEL = "gemini-4-hydrogen"
DEFAULT_IMAGE_MODEL = "gemini-3.1-flash-lite-image"
DEFAULT_TTS_MODEL = "gemini-3.8-flash-lite-tts"
TTS_MODEL_FALLBACKS = ("gemini-3.8-flash-tts",)
VIDEO_WIDTH = 1280
VIDEO_HEIGHT = 720
VIDEO_FPS = 24
SCENE_PADDING_SECONDS = 0.45
ALLOWED_VOICES = ("Sulafat", "Vindemiatrix", "Achird", "Leda")
LEGACY_VOICE_MAP = {
    "he-IL-HilaNeural": "Sulafat",
    "he-IL-AvriNeural": "Achird",
}
VOICE_STYLES = {
    "Sulafat": "warm, gentle, comforting Hebrew children's storybook narrator, calm and unhurried pace",
    "Vindemiatrix": "soft, soothing Hebrew bedtime storyteller, slow calm and reassuring rhythm",
    "Achird": "friendly, warm, cheerful Hebrew children's storyteller, clear and relaxed pace",
    "Leda": "light, curious, gentle Hebrew storybook narrator, clear and pleasant pace",
}
PROJECT_ROOT = Path(__file__).resolve().parent.parent
BG_MUSIC_ASSET_PATH = PROJECT_ROOT / "assets" / "bg_music.mp3"
CHARACTER_MASTER_REF_PATH = PROJECT_ROOT / "assets" / "world_kids_character_master.jpg"
SERIES_INTRO_PATH = PROJECT_ROOT / "assets" / "series_intro.mp4"
SERIES_OUTRO_PATH = PROJECT_ROOT / "assets" / "series_outro.mp4"
TEXT_MODEL_FALLBACKS = ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite")


def get_bg_music_path() -> Optional[Path]:
    """Return assets/bg_music.mp3 only when commercial license review is explicitly confirmed."""
    if os.getenv("BG_MUSIC_LICENSE_CONFIRMED", "false").strip().lower() != "true":
        return None
    if BG_MUSIC_ASSET_PATH.exists() and BG_MUSIC_ASSET_PATH.stat().st_size > 0:
        return BG_MUSIC_ASSET_PATH
    return None


def is_bg_music_ready() -> bool:
    """Return True if background music is both license-confirmed and present on disk."""
    return get_bg_music_path() is not None


def normalize_voice(voice: str) -> str:
    """Map legacy Edge TTS voice names to Gemini 3.8 TTS voices and default safely."""
    cleaned = (voice or "").strip()
    mapped = LEGACY_VOICE_MAP.get(cleaned, cleaned)
    return mapped if mapped in ALLOWED_VOICES else ALLOWED_VOICES[0]

ProgressCallback = Callable[[int, str, Optional[dict]], None]


class DialogueBeat(BaseModel):
    """Single short conversational beat for living multi-character 2D TV episodes."""

    speaker: SpeakerId = Field(
        default="hero",
        description="Cast member speaking this line: hero (החבר הקטן), mom (אמא), dad (אבא), friend (נועה), or narrator.",
    )
    text_he: str = Field(
        description="Short lively spoken Hebrew line (5 to 14 words, ~2 to 4.5 seconds)."
    )
    emotion: EmotionType = Field(
        default="happy",
        description="Character facial expression & vocal mood for this beat.",
    )
    action: ActionType = Field(
        default="idle",
        description="Physical 2D cartoon action performed during this beat.",
    )
    camera_shot: CameraShotType = Field(
        default="two_shot",
        description="TV camera framing cut for this beat (wide, two_shot, closeup, reaction).",
    )
    sfx: SfxKind = Field(
        default="none",
        description="Optional gentle cartoon SFX accent at beat start.",
    )


class CinematicDirection(BaseModel):
    """Episode-specific direction for the existing scene renderer."""
    camera_move: Literal['push_in', 'pull_back', 'track_left', 'track_right', 'hold'] = 'push_in'
    focus_anchor_en: str = Field(default='', description='Visible story object or detail to follow.')
    continuity_note_en: str = Field(default='', description='Location, object position and lighting continuity.')
    music_cue: Literal['gentle', 'curious', 'reveal', 'resolve'] = 'gentle'


class Scene(BaseModel):
    """Single storyboard scene with Hebrew narration, optional dialogue beats, and illustration prompt."""

    scene_number: int = Field(ge=1, description="1-based scene index.")
    story_step: str = Field(default="", description="Narrative purpose of this scene in the episode.")
    visual_action_he: str = Field(default="", description="One visible action or discovery that advances the story.")
    visual_role: Literal["character_action", "environment_broll"] = Field(
        default="character_action",
        description="Use environment_broll only for a character-free establishing shot, nature cutaway, or close-up of a story object; use character_action whenever the hero or another cast member is visible.",
    )
    background_id: str = Field(
        default="",
        description="Stable identifier for the same location and camera layout across adjacent scenes. Empty if unknown.",
    )
    narration_he: str = Field(
        description="Warm, child-friendly Hebrew narration text, 18 to 28 words (or combined scene dialogue)."
    )
    image_prompt_en: str = Field(
        description=(
            "Detailed English illustration prompt for a bright children's storybook "
            "scene in 16:9 widescreen, no text or letters."
        )
    )
    motion_prompt_en: str = Field(
        default="",
        description=(
            "Short 1-sentence English Image-to-Video animation prompt describing gentle "
            "character expressions, small movements, and calm ambient motion for a 5-second clip."
        ),
    )
    setting_time: SettingTimeType = Field(
        default="day",
        description="Time-of-day lighting atmosphere for this scene (morning, day, sunset, night).",
    )
    dialogue_beats: list[DialogueBeat] = Field(
        default_factory=list,
        description="Optional list of 2-3 short lively dialogue beats between cast members for cartoon_tv mode.",
    )
    cinematic_direction: CinematicDirection = Field(default_factory=CinematicDirection)


class StoryPlan(BaseModel):
    """A compact episode outline, generated before the scene list."""

    goal: str = Field(default="", description="What the protagonist wants in this episode.")
    obstacle: str = Field(default="", description="A small, age-appropriate obstacle.")
    attempts: list[str] = Field(default_factory=list, description="Distinct attempts and their consequences.")
    resolution: str = Field(default="", description="How the protagonist helps resolve the obstacle.")
    emotional_ending: str = Field(default="", description="A concrete, reassuring final moment.")


class Storyboard(BaseModel):
    """Structured storyboard generated by Gemini."""

    youtube_title: str = Field(
        description="Engaging Hebrew YouTube video title for kids (max 95 characters)."
    )
    youtube_description: str = Field(
        description="Friendly Hebrew YouTube description for children and parents."
    )
    tags: list[str] = Field(
        description="8 to 15 relevant Hebrew and kids educational YouTube tags."
    )
    character_visual_anchor_en: str = Field(
        description=(
            "Consistent visual description in English of the main character "
            "(species/age, face, hair/fur, outfit, colors, storybook illustration style)."
        )
    )
    story_plan: StoryPlan = Field(
        default_factory=StoryPlan,
        description="Plan the causal story arc before writing the scenes.",
    )
    scenes: list[Scene] = Field(
        description="Ordered list of story scenes (18 to 30 scenes for 3-5 minutes)."
    )


def get_work_dir(job_id: str) -> Path:
    """Return the isolated temporary workspace directory for a job.

    Uses /tmp/{job_id} on Linux/Render per GEMINI.md, and falls back to the OS
    temp directory on Windows unless WORK_TMP_DIR is explicitly configured.
    """
    if os.name == "nt":
        base = Path(os.getenv("WORK_TMP_DIR", tempfile.gettempdir()))
    else:
        base = Path(os.getenv("WORK_TMP_DIR", "/tmp"))
    work_dir = base / job_id
    work_dir.mkdir(parents=True, exist_ok=True)
    return work_dir


def resolve_binary(name: str) -> str:
    """Resolve ffmpeg or ffprobe binary from env var or system PATH."""
    env_override = os.getenv(f"{name.upper()}_BIN")
    if env_override and Path(env_override).exists():
        return env_override

    found = shutil.which(name)
    if found:
        return found

    # Common Windows winget / local install paths as a convenience fallback
    if os.name == "nt":
        candidates = list(
            Path(os.getenv("LOCALAPPDATA", "")).glob(
                f"Microsoft/WinGet/Packages/*FFmpeg*/**/bin/{name}.exe"
            )
        )
        if candidates:
            return str(candidates[0])

    raise RuntimeError(
        f"הכלי '{name}' לא נמצא ב-PATH. יש להתקין FFmpeg או להגדיר {name.upper()}_BIN."
    )


def _create_genai_client() -> Optional[genai.Client]:
    """Create a google-genai client with a 180s HTTP timeout and no silent SDK retry hangs."""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None
    timeout_ms = int(os.getenv("GEMINI_HTTP_TIMEOUT_MS", "180000"))
    return genai.Client(
        api_key=api_key,
        http_options={"timeout": timeout_ms, "retry_options": {"attempts": 1}},
    )


def _create_genai_tts_client() -> Optional[genai.Client]:
    """Create a v1beta google-genai client with a 75s HTTP timeout and explicit app-level 429 handling."""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None
    timeout_ms = int(os.getenv("GEMINI_TTS_TIMEOUT_MS", "75000"))
    return genai.Client(
        api_key=api_key,
        http_options={
            "api_version": "v1beta",
            "timeout": timeout_ms,
            "retry_options": {"attempts": 1},
        },
    )


def _is_quota_or_payment_error(exc: Exception) -> bool:
    """Return True if an exception indicates a 402/429 quota or billing error."""
    status_code = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    if status_code in (402, 429):
        return True

    msg = str(exc).lower()
    keywords = (
        "402",
        "429",
        "resource_exhausted",
        "quota",
        "rate limit",
        "too many requests",
        "payment required",
        "billing",
        "credits",
    )
    return any(k in msg for k in keywords)


def _is_model_permission_or_unavailable_error(exc: Exception) -> bool:
    """Return True if an exception indicates permission/not-found/unavailable model error."""
    status_code = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    if status_code in (403, 404, 429, 503):
        return True

    msg = str(exc).lower()
    keywords = (
        "permission",
        "forbidden",
        "403",
        "404",
        "not found",
        "not_found",
        "unavailable",
        "does not have access",
        "unsupported model",
        "model not found",
        "resource_exhausted",
        "timed out",
        "timeout",
    )
    return any(k in msg for k in keywords)


def _build_text_model_candidates() -> list[str]:
    """Return ordered deduplicated text model candidates with automatic fallback."""
    primary = os.getenv("GEMINI_TEXT_MODEL", DEFAULT_TEXT_MODEL).strip() or DEFAULT_TEXT_MODEL
    candidates: list[str] = []
    for model_name in (primary,):
        if model_name and model_name not in candidates:
            candidates.append(model_name)
    return candidates


def _build_tts_model_candidates(studio_override: Optional[bool] = None) -> list[str]:
    """Return ordered deduplicated Gemini TTS model candidates with automatic fallback."""
    studio_mode = (
        studio_override
        if studio_override is not None
        else os.getenv("GEMINI_TTS_QUALITY", "standard").strip().lower() == "studio"
    )
    configured = os.getenv("GEMINI_TTS_MODEL", "").strip()
    primary = configured or (STUDIO_TTS_MODEL if studio_mode else DEFAULT_TTS_MODEL)
    order = (
        (primary,)
    )
    candidates: list[str] = []
    for model_name in order:
        if model_name and model_name not in candidates:
            candidates.append(model_name)
    return candidates


def _normalize_image_bytes(
    raw_bytes: bytes,
    output_path: Path,
    width: int = VIDEO_WIDTH,
    height: int = VIDEO_HEIGHT,
) -> Path:
    """Validate image bytes and save as exact 1280x720 RGB JPEG."""
    with Image.open(io.BytesIO(raw_bytes)) as img:
        rgb = img.convert("RGB")
        fitted = ImageOps.fit(
            rgb,
            (width, height),
            method=Image.Resampling.LANCZOS,
            centering=(0.5, 0.5),
        )
        output_path.parent.mkdir(parents=True, exist_ok=True)
        fitted.save(output_path, format="JPEG", quality=90, optimize=True)
    return output_path


def generate_storyboard(
    topic: str,
    target_age: str,
    duration_minutes: int,
    scene_count_override: Optional[int] = None,
    client: Optional[genai.Client] = None,
    series_character_lock: bool = True,
    character_anchor_override: Optional[str] = None,
    background_only_images: bool = False,
    concise_animated_shots: bool = False,
    cartoon_dialogue_mode: bool = False,
) -> Storyboard:
    """Generate a structured Hebrew kids storyboard via one attested Gemini model."""
    genai_client = client or _create_genai_client()
    if genai_client is None:
        raise RuntimeError(
            "משתנה הסביבה GEMINI_API_KEY אינו מוגדר. יש להגדיר מפתח API ליצירת התסריט."
        )

    duration_clamped = max(1, min(5, int(duration_minutes)))
    target_scenes = (
        scene_count_override
        if scene_count_override is not None
        else max(6, min(30, duration_clamped * 6))
    )

    locked_anchor = (
        character_anchor_override.strip()
        if character_anchor_override and character_anchor_override.strip()
        else (CHARACTER_ANCHOR_EN if series_character_lock else "")
    )
    series_block = ""
    if locked_anchor:
        series_block = (
            f"גיבור הסדרה הקבוע: '{CHARACTER_LABEL_HE}' בסדרת '{SERIES_NAME_HE}'.\n"
            f"התיאור הוויזואלי הנעול של הגיבור (השתמש בדיוק בו): {locked_anchor}\n"
            "דאג ש-'החבר הקטן' יהיה הגיבור הראשי בכל הסצנות, באווירה רגועה, חמה ומרגיעה "
            "(Low-Stimulation, מתאים גם לצפייה לפני השינה), ושהכותרת תכלול את השם 'החבר הקטן'.\n\n"
        )

    if cartoon_dialogue_mode:
        image_rule_line = (
            "4. לכל סצנה כתוב `image_prompt_en` באנגלית המתאר אך ורק **רקע 2D מצויר ונקי בסגנון סדרת טלוויזיה לילדים** "
            "(צבעי גואש חמימים, תאורה טבעית רכה, קווים נקיים, חדר/גינה/פארק/יער עם רצפה או שביל פתוח מקדימה לדמויות מונפשות) — "
            "**חובה בלי לצייר אף דמות, חיה או אדם ברקע**, ללא טקסט או אותיות. הגדר גם `setting_time` (`morning`/`day`/`sunset`/`night`). "
            "השתמש באותו `background_id` לסצנות באותו מקום ובאותה זווית. שמור על מיקום הדלתות, החלונות והחפצים. "
            "החלף מזהה רק כשנדרש רקע או מבט אחר. השאר מקום פנוי לדמויות בקדמת הפריים.\n"
        )
    elif background_only_images:
        image_rule_line = (
            "4. לכל סצנה כתוב `image_prompt_en` באנגלית המתאר אך ורק את **הרקע והסביבה** "
            "(חדר, יער, גינה, שמיים, צעצועים) בסגנון איור ספר ילדים מקורי 16:9 עם מרווח נקי מלפנים לדמות מונפשת — "
            "**בלי לצייר את הדמות הראשית או דמויות נוספות ברקע**, ללא טקסט או אותיות.\n"
        )
    else:
        image_rule_line = (
            "4. לכל סצנה כתוב `image_prompt_en` באנגלית המתאר את ההתרחשות, התאורה, הרקע והרגש בסצנה "
            "בסגנון איור ספר ילדים מקורי בפורמט רחב 16:9, ללא טקסט או אותיות. אין לחקות דמויות, מותגים, זיכיונות, אמנים או סגנון מזוהה של אולפן.\n"
        )

    if cartoon_dialogue_mode:
        narration_rule_line = (
            "2. כתוב ב-dialogue_beats שיחה בעברית מדוברת וטבעית. כל שורה מגיבה למה שנאמר או נראה קודם. "
            "בדרך כלל 1 עד 3 שורות קצרות, סביב 5 עד 14 מילים כל אחת. מותר משפט קצר יותר ומרווח לתגובה. "
            "השתמש ב-hero, mom, dad, friend, grandma, guide לפי הצורך. narrator מתאים כשיש מידע חיוני שאי אפשר להראות. "
            "תן לגיבור לשאול, לטעות בעדינות, לנסות ולהגיע לתובנה. הימנע מהסברים חוזרים וממוסר השכל בכל שורה. "
            "בחר לכל שורה emotion, action ו-camera_shot לפי מה שקורה. אפשר idle ו-none לעיתים קרובות. "
            "השתמש ב-wide להצגת מקום, closeup לגילוי ו-reaction לתגובה משמעותית. "
            "הוסף sfx עדין רק כשיש פעולה שניתן לשמוע. מלא narration_he בצירוף שורות הסצנה.\n"
        )
    elif concise_animated_shots:
        narration_rule_line = (
            "2. כתוב קריינות קצרה וטבעית, לרוב 10 עד 14 מילים. השאר מקום לפעולה ולתגובה כשצריך.\n"
        )
    else:
        narration_rule_line = (
            "2. כתוב קריינות טבעית בקצב נוח, לרוב 18 עד 28 מילים לסצנה. שנה את האורך לפי הפעולה והרגש. "
            "תאר את מה שחשוב להבנה והימנע מתיאור חוזר של כל מה שרואים.\n"
        )
    motion_rule_line = (
        "5. כתוב motion_prompt_en באנגלית עם פעולה ברורה אחת, הכנה ותוצאה. "
        "הוסף תנועת מצלמה עדינה או רקע חי רק כשהם תומכים ברגע. ברגע רגשי אפשר מצלמה יציבה. ללא טקסט.\n"
        "מלא cinematic_direction לכל סצנה. בחר תנועת מצלמה לפי הפעולה, פרט עוגן חזותי "
        "שהילד יכול לעקוב אחריו, ושמור על מיקומו ותאורתו בסצנות סמוכות. "
        "סמן reveal רק בגילוי משמעותי ו-resolve בסיום. העדף תנועה רגועה ורציפה.\n"
    )
    video_role_rule_line = (
        "6. מלא visual_role לכל סצנה: בערך 20% מהסצנות יהיו environment_broll — שוטי אווירה ללא הגיבור, "
        "כגון נוף, מזג אוויר, חפץ סיפור או תקריב טבע; image_prompt_en שלהן חייב לציין שאין דמויות או אנשים. "
        "כל סצנה עם הגיבור, דיאלוג או פעולה רגשית תהיה character_action. "
        "אל תסמן סצנה עם דמות כ-environment_broll.\n"
    )

    prompt = (
        "אתה יוצר תוכן חינוכי וקסום לערוץ יוטיוב לילדים בעברית.\n"
        f"{series_block}"
        f"נושא הסרטון: {topic}\n"
        f"גיל יעד: {target_age}\n"
        f"מספר סצנות מדויק נדרש: {target_scenes} סצנות.\n\n"
        f"משך היעד הוא כ-{duration_clamped} דקות. כוון לכ-{duration_clamped * 90} עד {duration_clamped * 110} מילים מדוברות בסך הכול, "
        "בהתחשב בהפסקות ובקצב הקריינות. חלק את הזמן לפי חשיבות הרגעים.\n"
        "דרישות מחייבות:\n"
        "1. כתוב סיפור רציף, חם, מהנה, בטוח וחינוכי בעברית טבעית ותקנית לילדים.\n"
        f"עקרונות לגיל היעד {target_age} {age_guidance(target_age)}\n"
        "מלא תחילה את story_plan בעברית. בחר מטרה, מכשול קטן, ניסיונות שונים ותוצאה שהגיבור שותף לה. "
        "פתח ברגע מסקרן כבר בתחילת הסיפור. כל ניסיון משנה משהו ומוביל לסצנה הבאה. "
        "סיים בתמונה רגשית מוחשית שמחזירה למטרה. בסיפור שינה שמור על מתח נמוך וקצב רגוע. "
        "בכל סצנה מלא story_step ו-visual_action_he כדי להבהיר את תפקידה ואת הפעולה הנראית. "
        "שמור על זהות החפצים, מיקומם וידע הדמויות לאורך הסיפור.\n"
        f"{narration_rule_line}"
        "3. הגדר `character_visual_anchor_en` באנגלית: תיאור ויזואלי מדויק ועקבי של הדמות הראשית "
        "(מראה, צבעים, בגדים, הבעה וסגנון איור 3D storybook מקורי, רך וצבעוני שאינו מחקה אולפן או זיכיון מוכר).\n"
        f"{image_rule_line}"
        f"{motion_rule_line}"
        f"{video_role_rule_line}"
        "7. התוכן, הדיאלוגים, העלילה ושמות הדמויות חייבים להיות מקוריים. אין לחקות יצירה קיימת.\n"
        "8. הפק `youtube_title` מושך בעברית (עד 90 תווים), `youtube_description` נעים להורים וילדים, "
        "ורשימת `tags` רלוונטית.\n"
        "החזר JSON תקין התואם במדויק לסכמה המבוקשת."
    )

    candidate_models = _build_text_model_candidates()
    interaction = None
    last_exc: Optional[Exception] = None

    for idx, candidate_model in enumerate(candidate_models):
        try:
            require_free_quota("GEMINI_TEXT", candidate_model)
            interaction = genai_client.interactions.create(
                model=candidate_model,
                input=prompt,
                timeout=150.0,
                response_format={
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": Storyboard.model_json_schema(),
                },
            )
            if idx > 0:
                logger.info("Storyboard generated via fallback text model: %s", candidate_model)
            break
        except Exception as exc:
            last_exc = exc
            has_next = idx < len(candidate_models) - 1
            if has_next and _is_model_permission_or_unavailable_error(exc):
                logger.warning(
                    "Text model '%s' failed (%s). Falling back to '%s'...",
                    candidate_model,
                    exc,
                    candidate_models[idx + 1],
                )
                continue
            raise

    if interaction is None:
        raise RuntimeError(f"כשל בהפקת תסריט מכל מודלי הטקסט: {last_exc}") from last_exc

    raw_json = getattr(interaction, "output_text", None)
    if not raw_json:
        raise RuntimeError("המודל לא החזיר פלט טקסט מובנה עבור התסריט.")

    storyboard = Storyboard.model_validate_json(raw_json)
    if not storyboard.scenes:
        raise RuntimeError("התסריט שהתקבל אינו מכיל סצנות.")

    for warning in storyboard_warnings(storyboard.scenes):
        logger.info("Storyboard review: %s", warning)

    # Enforce locked series visual anchor so character appearance stays identical across episodes
    if locked_anchor:
        storyboard.character_visual_anchor_en = locked_anchor

    # Ensure sequential 1-based numbering
    for idx, scene in enumerate(storyboard.scenes, start=1):
        scene.scene_number = idx

    return storyboard


def _download_pollinations_image(
    prompt: str,
    output_path: Path,
    seed: int = 42,
    width: int = VIDEO_WIDTH,
    height: int = VIDEO_HEIGHT,
) -> Path:
    """Download one illustration only after a fresh, account-attested $0 quota check."""
    require_free_quota("POLLINATIONS_IMAGE", "pollinations-image")
    encoded_prompt = quote(prompt, safe="")
    url = (
        f"https://image.pollinations.ai/prompt/{encoded_prompt}"
        f"?width={width}&height={height}&nologo=true&seed={seed}"
    )

    headers = {"User-Agent": "kids-youtube-studio/1.0"}
    pollinations_key = os.getenv("POLLINATIONS_API_KEY", "").strip()
    if pollinations_key:
        headers["Authorization"] = f"Bearer {pollinations_key}"

    last_error: Optional[Exception] = None
    for attempt in range(1, 2):
        try:
            resp = requests.get(url, timeout=90, headers=headers)
            if resp.status_code in (402, 429, 503):
                body_text = resp.text[:400]
                retry_match = re.search(r"retry after\s+(\d+)\s*s", body_text, re.IGNORECASE)
                wait_seconds = int(retry_match.group(1)) + 2 if retry_match else (46 if resp.status_code == 402 else 5 * attempt)
                wait_seconds = min(65, max(3, wait_seconds))
                logger.warning(
                    "Pollinations rate limit/status %d (attempt %d/4). Waiting %ds before retry...",
                    resp.status_code,
                    attempt,
                    wait_seconds,
                )
                last_error = RuntimeError(f"HTTP {resp.status_code}: {body_text}")
                if attempt < 1:
                    time.sleep(wait_seconds)
                    continue
                resp.raise_for_status()

            resp.raise_for_status()
            content_type = resp.headers.get("Content-Type", "").lower()
            if "image" not in content_type and len(resp.content) < 1024:
                raise RuntimeError(f"תגובה לא תקינה מ-Pollinations ({content_type})")
            return _normalize_image_bytes(resp.content, output_path, width=width, height=height)
        except Exception as exc:
            last_error = exc
            logger.warning("Pollinations attempt %d/4 failed: %s", attempt, exc)
            if attempt < 1:
                time.sleep(3 * attempt)

    raise RuntimeError(f"כשל בהפקת תמונה דרך Pollinations: {last_error}") from last_error


def generate_image_with_fallback(
    prompt: str,
    output_path: Path,
    reference_image_path: Optional[Path] = None,
    character_anchor: str = "",
    client: Optional[genai.Client] = None,
    seed: int = 42,
    width: int = VIDEO_WIDTH,
    height: int = VIDEO_HEIGHT,
) -> Literal["gemini", "pollinations"]:
    """Prefer the independently verified $0 provider; Gemini is a gated last resort.

    Pollinations is always attempted first. Gemini is considered only when
    Pollinations fails, GEMINI_IMAGE_FALLBACK_ENABLED=true, and fresh $0 quota
    evidence exists for the exact configured model. Paid usage is never enabled
    by this fallback flag.
    """
    image_model = os.getenv("GEMINI_IMAGE_MODEL", DEFAULT_IMAGE_MODEL).strip() or DEFAULT_IMAGE_MODEL

    full_prompt = (
        f"{character_anchor}. {prompt}. "
        "Vibrant children's storybook illustration, cinematic warm lighting, 16:9 widescreen, "
        "clean frame, no text, no letters, no watermark."
    ).strip()

    pollinations_error: Optional[Exception] = None
    try:
        _download_pollinations_image(
            prompt=full_prompt,
            output_path=output_path,
            seed=seed,
            width=width,
            height=height,
        )
        return "pollinations"
    except Exception as exc:
        pollinations_error = exc
        logger.warning(
            "Primary free image provider unavailable; checking explicitly enabled Gemini last resort (%s).",
            type(exc).__name__,
        )

    if os.getenv("GEMINI_IMAGE_FALLBACK_ENABLED", "false").strip().lower() != "true":
        raise RuntimeError(
            "יצירת התמונה הופסקה: ספק התמונות החינמי אינו זמין, ומעבר ל-Gemini כמוצא אחרון לא הופעל. "
            "לא נשלחה בקשת Gemini ולא נוצר חיוב."
        ) from pollinations_error

    # The fallback flag does not authorize paid usage. The exact Gemini model
    # must independently pass the same fresh, account-attested $0 quota gate.
    require_free_quota("GEMINI_IMAGE", image_model)
    genai_client = client if client is not None else _create_genai_client()
    if genai_client is None:
        raise RuntimeError("Gemini image fallback was enabled but no Gemini client is configured.")

    if reference_image_path and reference_image_path.exists():
        ref_bytes = reference_image_path.read_bytes()
        input_payload = [
            {
                "type": "text",
                "text": (
                    "Keep the exact same main character design, colors, and storybook "
                    f"art style shown in the reference image. Draw this new scene: {full_prompt}"
                ),
            },
            {
                "type": "image",
                "data": base64.b64encode(ref_bytes).decode("utf-8"),
                "mime_type": "image/jpeg",
            },
        ]
    else:
        input_payload = full_prompt

    try:
        interaction = genai_client.interactions.create(
            model=image_model,
            input=input_payload,
            timeout=45.0,
            response_format={"type": "image", "aspect_ratio": "16:9"},
        )
        output_image = getattr(interaction, "output_image", None)
        if output_image and getattr(output_image, "data", None):
            img_bytes = base64.b64decode(output_image.data)
            _normalize_image_bytes(img_bytes, output_path, width=width, height=height)
            return "gemini"
        raise RuntimeError("מודל התמונות של Gemini לא החזיר נתוני תמונה.")
    except Exception as exc:
        logger.error("Gemini last-resort image generation failed (%s).", type(exc).__name__)
        raise RuntimeError(
            "יצירת התמונה נכשלה גם במוצא האחרון Gemini. לא יתבצע ניסיון נוסף אוטומטי."
        ) from exc


def probe_media_duration(media_path: Path) -> float:
    """Measure exact media duration in seconds using ffprobe."""
    ffprobe_bin = resolve_binary("ffprobe")
    cmd = [
        ffprobe_bin,
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(media_path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=True)
    duration = float(result.stdout.strip())
    if duration <= 0:
        raise RuntimeError(f"אורך מדיה לא תקין עבור {media_path.name}: {duration}")
    return duration


_LAST_TTS_CALL_MONOTONIC = 0.0


def _pace_tts_request() -> None:
    """Keep a polite minimum gap between Gemini TTS requests to avoid 429 RPM bursts."""
    global _LAST_TTS_CALL_MONOTONIC
    if os.getenv("PYTEST_CURRENT_TEST"):
        return
    min_interval = float(os.getenv("GEMINI_TTS_MIN_INTERVAL_SEC", "1.8"))
    if min_interval <= 0:
        return
    now = time.monotonic()
    elapsed = now - _LAST_TTS_CALL_MONOTONIC
    if _LAST_TTS_CALL_MONOTONIC > 0 and elapsed < min_interval:
        time.sleep(min_interval - elapsed)
    _LAST_TTS_CALL_MONOTONIC = time.monotonic()


PIPER_HE_NOA_REPO = "thewh1teagle/piper-he-noa"
PIPER_HE_NOA_FILES = {
    "he_IL-noa-medium.onnx": "https://huggingface.co/thewh1teagle/piper-he-noa/resolve/main/he_IL-noa-medium.onnx",
    "he_IL-noa-medium.onnx.json": "https://huggingface.co/thewh1teagle/piper-he-noa/resolve/main/he_IL-noa-medium.onnx.json",
}


def resolve_animation_kit_tts_provider(preferred: Optional[str] = None) -> str:
    """Choose a local Hebrew voice unless Gemini TTS is explicitly free and attested."""
    selected = (preferred or os.getenv("KAGGLE_TTS_PROVIDER", "auto")).strip().lower()
    if selected in ("piper", "piper-he-noa"):
        return "piper-he-noa"
    if selected in ("gemini", "gemini-tts"):
        if not os.getenv("GEMINI_API_KEY", "").strip():
            raise ProviderExecutionBlocked("Gemini TTS נבחר במפורש אך GEMINI_API_KEY חסר.")
        model = _build_tts_model_candidates()[0]
        require_free_quota("GEMINI_TTS", model)
        return "gemini"
    if selected != "auto":
        raise ValueError(f"Unsupported KAGGLE_TTS_PROVIDER: {selected}")

    if not os.getenv("GEMINI_API_KEY", "").strip():
        return "piper-he-noa"
    model = _build_tts_model_candidates()[0]
    try:
        require_free_quota("GEMINI_TTS", model)
    except ProviderExecutionBlocked:
        return "piper-he-noa"
    return "gemini"


def _ensure_piper_he_noa_assets() -> tuple[Path, Path]:
    cache_dir = Path(
        os.getenv(
            "PIPER_MODEL_CACHE_DIR",
            str(Path(tempfile.gettempdir()) / "kids-youtube-studio" / "piper-he-noa"),
        )
    )
    cache_dir.mkdir(parents=True, exist_ok=True)
    paths = {name: cache_dir / name for name in PIPER_HE_NOA_FILES}
    for filename, url in PIPER_HE_NOA_FILES.items():
        target = paths[filename]
        if target.is_file() and target.stat().st_size > 1024:
            continue
        logger.info("Downloading licensed Hebrew Piper voice asset: %s", filename)
        response = requests.get(url, stream=True, timeout=(15, 180))
        response.raise_for_status()
        with target.open("wb") as handle:
            for chunk in response.iter_content(chunk_size=1024 * 1024):
                if chunk:
                    handle.write(chunk)
        if not target.is_file() or target.stat().st_size <= 1024:
            raise RuntimeError(f"Downloaded Piper asset is incomplete: {filename}")
    return paths["he_IL-noa-medium.onnx"], paths["he_IL-noa-medium.onnx.json"]


def _generate_piper_he_noa(text_he: str, output_path: Path) -> float:
    """Synthesize Hebrew narration locally with the CC-BY-4.0 Piper Noa voice."""
    piper_binary = shutil.which("piper")
    if not piper_binary:
        raise RuntimeError("piper-tts is not installed; install requirements.txt before using Piper TTS.")
    model_path, _config_path = _ensure_piper_he_noa_assets()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        [piper_binary, "--model", str(model_path), "--output_file", str(output_path)],
        input=f"{text_he.strip()}\n",
        capture_output=True,
        text=True,
        timeout=180,
    )
    if result.returncode != 0:
        raise RuntimeError(f"Piper Hebrew TTS failed: {(result.stderr or result.stdout)[-1200:]}")
    if not output_path.is_file() or output_path.stat().st_size < 1024:
        raise RuntimeError("Piper Hebrew TTS returned an empty or invalid WAV file.")
    return probe_media_duration(output_path)


def generate_scene_narration(
    text_he: str,
    voice: str,
    output_path: Path,
    client: Optional[genai.Client] = None,
    style_override: Optional[str] = None,
    studio_tts_quality: Optional[bool] = None,
    provider: Literal["gemini", "piper-he-noa", "auto"] = "gemini",
) -> float:
    """Generate Hebrew WAV narration via attested Gemini TTS or local Piper Noa."""
    selected_provider = resolve_animation_kit_tts_provider(provider) if provider == "auto" else provider
    if selected_provider == "piper-he-noa":
        return _generate_piper_he_noa(text_he, output_path)
    tts_client = client if client is not None else _create_genai_tts_client()
    if tts_client is None:
        raise RuntimeError(
            "משתנה הסביבה GEMINI_API_KEY אינו מוגדר. יש להגדיר מפתח API להפקת קריינות ב-Gemini TTS."
        )

    selected_voice = normalize_voice(voice)
    style = (
        style_override.strip()
        if style_override and style_override.strip()
        else VOICE_STYLES.get(
            selected_voice,
            "warm, gentle, calm Hebrew children's storybook narrator, unhurried pace",
        )
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)

    candidate_models = _build_tts_model_candidates(studio_override=studio_tts_quality)
    last_exc: Optional[Exception] = None

    for idx, candidate_model in enumerate(candidate_models):
        has_next = idx < len(candidate_models) - 1
        max_attempts = 1
        for attempt in range(1, max_attempts + 1):
            try:
                _pace_tts_request()
                require_free_quota("GEMINI_TTS", candidate_model)
                interaction = tts_client.interactions.create(
                    model=candidate_model,
                    timeout=45.0,
                    input=[
                        {
                            "type": "user_input",
                            "content": [
                                {
                                    "type": "text",
                                    "text": text_he,
                                    "annotations": [
                                        {
                                            "type": "speech_metadata",
                                            "style": style,
                                        }
                                    ],
                                }
                            ],
                        }
                    ],
                    response_format={"type": "audio"},
                    generation_config={
                        "speech_config": [
                            {"voice": selected_voice},
                        ]
                    },
                )
                output_audio = getattr(interaction, "output_audio", None)
                audio_b64 = getattr(output_audio, "data", None) if output_audio else None
                if not audio_b64:
                    raise RuntimeError(f"מודל הקריינות {candidate_model} לא החזיר נתוני אודיו.")

                audio_bytes = base64.b64decode(audio_b64)
                if len(audio_bytes) < 128:
                    raise RuntimeError(f"קובץ האודיו שהתקבל מ-{candidate_model} ריק או קטן מדי.")

                output_path.write_bytes(audio_bytes)
                if idx > 0:
                    logger.info("Narration synthesized via fallback TTS model: %s", candidate_model)
                return probe_media_duration(output_path)
            except Exception as exc:
                last_exc = exc
                is_quota = _is_quota_or_payment_error(exc)
                is_transient = (
                    is_quota
                    or "503" in str(exc)
                    or "unavailable" in str(exc).lower()
                    or "timeout" in str(exc).lower()
                    or "timed out" in str(exc).lower()
                )
                # On 429, immediately switch to the fallback TTS model (separate RPM quota bucket) if available
                if is_quota and has_next:
                    logger.warning(
                        "Gemini TTS '%s' hit 429 rate limit. Switching immediately to fallback model '%s'...",
                        candidate_model,
                        candidate_models[idx + 1],
                    )
                    break
                if attempt < max_attempts and is_transient:
                    wait_seconds = (15 * attempt) if is_quota else (4 * attempt)
                    logger.warning(
                        "Gemini TTS '%s' transient error (attempt %d/%d: %s). Retrying in %ds...",
                        candidate_model,
                        attempt,
                        max_attempts,
                        exc,
                        wait_seconds,
                    )
                    time.sleep(wait_seconds)
                    continue
                if has_next and _is_model_permission_or_unavailable_error(exc):
                    logger.warning(
                        "Gemini TTS model '%s' failed (%s). Falling back to '%s'...",
                        candidate_model,
                        exc,
                        candidate_models[idx + 1],
                    )
                    break
                raise

    raise RuntimeError(f"כשל בהפקת קריינות דרך Gemini TTS: {last_exc}") from last_exc


def create_scene_clip(
    image_path: Path,
    audio_path: Path,
    audio_duration: float,
    output_path: Path,
    scene_number: int,
    padding_seconds: float = SCENE_PADDING_SECONDS,
    cinematic_motion: bool = True,
    cinematic_move: str = 'auto',
) -> Path:
    """Turn a scene image and narration WAV into a 720p/24fps MP4 clip with varied motion & fades."""
    ffmpeg_bin = resolve_binary("ffmpeg")
    clip_duration = audio_duration + padding_seconds
    total_frames = max(1, int(round(clip_duration * VIDEO_FPS)))
    fade_dur = min(0.25, clip_duration / 4.0)
    fade_out_start = max(0.0, clip_duration - fade_dur)

    # Varied calm storybook camera motions (4-beat cycle: Zoom-In, Pan-Right, Zoom-Out, Pan-Left)
    motion_kind = ({'push_in': 1, 'track_right': 2, 'pull_back': 3, 'track_left': 0, 'hold': 4}
                   .get(cinematic_move, scene_number % 4) if cinematic_motion else scene_number % 4)
    if motion_kind == 1:
        zoom_expr = f"1.0+0.08*on/{total_frames}"
        x_expr = "iw/2-(iw/zoom/2)"
        y_expr = "ih/2-(ih/zoom/2)"
    elif motion_kind == 2:
        zoom_expr = "1.08"
        x_expr = f"(iw-iw/zoom)*on/{total_frames}"
        y_expr = "ih/2-(ih/zoom/2)"
    elif motion_kind == 3:
        zoom_expr = f"1.08-0.08*on/{total_frames}"
        x_expr = "iw/2-(iw/zoom/2)"
        y_expr = "ih/2-(ih/zoom/2)"
    elif motion_kind == 4:
        zoom_expr = f"1.02+0.005*on/{total_frames}"
        x_expr = "iw/2-(iw/zoom/2)"
        y_expr = "ih/2-(ih/zoom/2)"
    else:
        zoom_expr = "1.08"
        x_expr = f"(iw-iw/zoom)*(1-on/{total_frames})"
        y_expr = "ih/2-(ih/zoom/2)"

    # 1600x900 intermediate canvas keeps zoompan smooth while staying safe inside Render Free 512MB RAM
    vf = (
        "scale=1600:900:force_original_aspect_ratio=increase,"
        "crop=1600:900,"
        f"zoompan=z='{zoom_expr}':x='{x_expr}':y='{y_expr}':"
        f"d={total_frames}:s={VIDEO_WIDTH}x{VIDEO_HEIGHT}:fps={VIDEO_FPS},"
        + ('' if cinematic_motion else f"fade=t=in:st=0:d={fade_dur:.3f},fade=t=out:st={fade_out_start:.3f}:d={fade_dur:.3f},")
        + "format=yuv420p"
    )
    af = f"apad=pad_dur={padding_seconds:.2f}"

    cmd = [
        ffmpeg_bin,
        "-y",
        "-threads",
        "2",
        "-loop",
        "1",
        "-i",
        str(image_path),
        "-i",
        str(audio_path),
        "-vf",
        vf,
        "-af",
        af,
        "-t",
        f"{clip_duration:.3f}",
        "-c:v",
        "libx264",
        "-preset",
        "superfast",
        "-crf",
        "23",
        "-pix_fmt",
        "yuv420p",
        "-r",
        str(VIDEO_FPS),
        "-c:a",
        "aac",
        "-ar",
        "44100",
        "-ac",
        "2",
        "-b:a",
        "128k",
        "-movflags",
        "+faststart",
        str(output_path),
    ]

    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(
            f"שגיאת FFmpeg ביצירת קליפ לסצנה {scene_number}: {result.stderr[-600:]}"
        )
    return output_path


def create_animated_scene_clip(
    video_path: Path,
    audio_path: Path,
    audio_duration: float,
    output_path: Path,
    scene_number: int,
    padding_seconds: float = SCENE_PADDING_SECONDS,
    cinematic_motion: bool = True,
) -> Path:
    """Normalize an uploaded animated MP4 clip and smoothly sync it to Hebrew narration without hard loop jumps."""
    ffmpeg_bin = resolve_binary("ffmpeg")
    clip_duration = audio_duration + padding_seconds
    fade_dur = min(0.25, clip_duration / 4.0)
    fade_out_start = max(0.0, clip_duration - fade_dur)

    try:
        src_duration = probe_media_duration(video_path)
    except Exception:
        src_duration = 5.0

    base_scale = (
        f"scale={VIDEO_WIDTH}:{VIDEO_HEIGHT}:force_original_aspect_ratio=increase,"
        f"crop={VIDEO_WIDTH}:{VIDEO_HEIGHT},"
        f"fps={VIDEO_FPS}"
    )
    end_fades = 'format=yuv420p' if cinematic_motion else (
        f"fade=t=in:st=0:d={fade_dur:.3f},"
        f"fade=t=out:st={fade_out_start:.3f}:d={fade_dur:.3f},"
        "format=yuv420p"
    )
    af = f"apad=pad_dur={padding_seconds:.2f}"

    if clip_duration <= src_duration + 0.05:
        # Clip is already long enough: play straight through once with zero looping
        cmd = [
            ffmpeg_bin,
            "-y",
            "-threads",
            "2",
            "-i",
            str(video_path),
            "-i",
            str(audio_path),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-vf",
            f"{base_scale},{end_fades}",
            "-af",
            af,
            "-t",
            f"{clip_duration:.3f}",
            "-c:v",
            "libx264",
            "-preset",
            "superfast",
            "-crf",
            "23",
            "-pix_fmt",
            "yuv420p",
            "-r",
            str(VIDEO_FPS),
            "-c:a",
            "aac",
            "-ar",
            "44100",
            "-ac",
            "2",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
            str(output_path),
        ]
    elif clip_duration <= src_duration * 1.38:
        # Gentle cinematic stretch (up to ~0.72x speed) so it fills the shot seamlessly with zero loop cut
        stretch = clip_duration / max(0.5, src_duration)
        cmd = [
            ffmpeg_bin,
            "-y",
            "-threads",
            "2",
            "-i",
            str(video_path),
            "-i",
            str(audio_path),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-vf",
            f"{base_scale},setpts={stretch:.4f}*PTS,{end_fades}",
            "-af",
            af,
            "-t",
            f"{clip_duration:.3f}",
            "-c:v",
            "libx264",
            "-preset",
            "superfast",
            "-crf",
            "23",
            "-pix_fmt",
            "yuv420p",
            "-r",
            str(VIDEO_FPS),
            "-c:a",
            "aac",
            "-ar",
            "44100",
            "-ac",
            "2",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
            str(output_path),
        ]
    else:
        # Seamless ping-pong (forward + reverse) loop so motion flows smoothly without snapping back to frame 0
        ping_pong_cycles = max(1, int(clip_duration // max(1.0, src_duration * 2.0)) + 1)
        filter_complex = (
            f"[0:v]{base_scale},split[fwd][rev_in];"
            "[rev_in]reverse[rev];"
            f"[fwd][rev]concat=n=2:v=1:a=0,loop=loop={ping_pong_cycles}:size=32767:start=0,{end_fades}[vout]"
        )
        cmd = [
            ffmpeg_bin,
            "-y",
            "-threads",
            "2",
            "-i",
            str(video_path),
            "-i",
            str(audio_path),
            "-filter_complex",
            filter_complex,
            "-map",
            "[vout]",
            "-map",
            "1:a:0",
            "-af",
            af,
            "-t",
            f"{clip_duration:.3f}",
            "-c:v",
            "libx264",
            "-preset",
            "superfast",
            "-crf",
            "23",
            "-pix_fmt",
            "yuv420p",
            "-r",
            str(VIDEO_FPS),
            "-c:a",
            "aac",
            "-ar",
            "44100",
            "-ac",
            "2",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
            str(output_path),
        ]

    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(
            f"שגיאת FFmpeg בעיבוד קליפ מונפש לסצנה {scene_number}: {result.stderr[-600:]}"
        )
    return output_path


def _normalize_bumper_clip(source_path: Path, output_path: Path) -> Path:
    """Normalize an optional series intro/outro bumper to match 720p/24fps/44.1kHz stereo."""
    ffmpeg_bin = resolve_binary("ffmpeg")
    vf = (
        f"scale={VIDEO_WIDTH}:{VIDEO_HEIGHT}:force_original_aspect_ratio=increase,"
        f"crop={VIDEO_WIDTH}:{VIDEO_HEIGHT},"
        f"fps={VIDEO_FPS},format=yuv420p"
    )
    cmd = [
        ffmpeg_bin,
        "-y",
        "-threads",
        "2",
        "-i",
        str(source_path),
        "-f",
        "lavfi",
        "-i",
        "anullsrc=channel_layout=stereo:sample_rate=44100",
        "-vf",
        vf,
        "-map",
        "0:v:0",
        "-map",
        "0:a:0?",
        "-map",
        "1:a:0",
        "-shortest",
        "-c:v",
        "libx264",
        "-preset",
        "superfast",
        "-crf",
        "23",
        "-pix_fmt",
        "yuv420p",
        "-r",
        str(VIDEO_FPS),
        "-c:a",
        "aac",
        "-ar",
        "44100",
        "-ac",
        "2",
        "-b:a",
        "128k",
        "-movflags",
        "+faststart",
        str(output_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"שגיאת FFmpeg בנרמול פתיח/סגיר: {res.stderr[-600:]}")
    return output_path


def _merge_clips_with_cartoon_xfade(
    ordered_clips: list[Path],
    output_path: Path,
    ffmpeg_bin: str,
    fade_duration: float = 0.36,
) -> bool:
    """Merge <=10 clips with smooth cartoon xfade transitions (circleopen / fade / circleclose)."""
    if len(ordered_clips) < 2 or len(ordered_clips) > 10:
        return False
    try:
        durations = [probe_media_duration(c) for c in ordered_clips]
    except Exception:
        return False
    if any(d <= fade_duration * 2.2 for d in durations):
        return False

    inputs: list[str] = []
    for clip in ordered_clips:
        inputs.extend(["-i", str(clip)])

    filter_parts: list[str] = []
    v_prev = "0:v"
    a_prev = "0:a"
    running_dur = durations[0]

    for idx in range(1, len(ordered_clips)):
        offset = max(0.1, running_dur - fade_duration)
        if idx == 1:
            trans = "circleopen"
        elif idx == len(ordered_clips) - 1:
            trans = "circleclose"
        else:
            trans = "fade"
        v_out = f"v{idx}"
        a_out = f"a{idx}"
        filter_parts.append(
            f"[{v_prev}][{idx}:v]xfade=transition={trans}:duration={fade_duration:.2f}:offset={offset:.3f}[{v_out}]"
        )
        filter_parts.append(
            f"[{a_prev}][{idx}:a]acrossfade=d={fade_duration:.2f}:c1=tri:c2=tri[{a_out}]"
        )
        v_prev = v_out
        a_prev = a_out
        running_dur = running_dur + durations[idx] - fade_duration

    cmd = [
        ffmpeg_bin,
        "-y",
        "-loglevel",
        "error",
        "-threads",
        "2",
        *inputs,
        "-filter_complex",
        ";".join(filter_parts),
        "-map",
        f"[{v_prev}]",
        "-map",
        f"[{a_prev}]",
        "-c:v",
        "libx264",
        "-preset",
        "superfast",
        "-crf",
        "22",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-ar",
        "44100",
        "-ac",
        "2",
        "-b:a",
        "160k",
        "-movflags",
        "+faststart",
        str(output_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        logger.warning("Cartoon xfade merge fell back to concat copy: %s", res.stderr[-300:])
        return False
    return output_path.is_file() and output_path.stat().st_size > 0


def concat_and_mix_video(
    clip_paths: list[Path],
    work_dir: Path,
    output_path: Path,
    bg_music_path: Optional[Path] = None,
    use_procedural_bed: bool = False,
    auto_duck: bool = False,
    intro_clip_override: Optional[Path] = None,
    outro_clip_override: Optional[Path] = None,
    music_mood: MusicMood = "playful",
    cartoon_transitions: bool = False,
    cinematic_transitions: bool = False,
) -> Path:
    """Concatenate all scene clips and optionally mix background music (with voice ducking for TV mode)."""
    ffmpeg_bin = resolve_binary("ffmpeg")
    if not clip_paths:
        raise RuntimeError("אין קליפים לאיחוד.")

    resolved_bg_music = bg_music_path if bg_music_path is not None else get_bg_music_path()
    is_procedural = False
    if resolved_bg_music is None and use_procedural_bed:
        resolved_bg_music = synthesize_cartoon_music_bed(work_dir / "procedural_bed.wav", mood=music_mood)
        is_procedural = True

    ordered_clips: list[Path] = []
    if SERIES_INTRO_PATH.exists() and SERIES_INTRO_PATH.stat().st_size > 0:
        ordered_clips.append(_normalize_bumper_clip(SERIES_INTRO_PATH, work_dir / "bumper_intro.mp4"))
    elif intro_clip_override is not None and intro_clip_override.is_file():
        ordered_clips.append(intro_clip_override)

    ordered_clips.extend(clip_paths)

    if SERIES_OUTRO_PATH.exists() and SERIES_OUTRO_PATH.stat().st_size > 0:
        ordered_clips.append(_normalize_bumper_clip(SERIES_OUTRO_PATH, work_dir / "bumper_outro.mp4"))
    elif outro_clip_override is not None and outro_clip_override.is_file():
        ordered_clips.append(outro_clip_override)

    max_bridge_clips = int(os.getenv("CINEMATIC_BRIDGES_MAX_CLIPS", "12"))
    if cinematic_transitions and 1 < len(ordered_clips) <= max_bridge_clips:
        ordered_clips = bridge_clips(ordered_clips, work_dir, ffmpeg_bin,
                                     [probe_media_duration(p) for p in ordered_clips])

    merged_path = work_dir / "merged_no_music.mp4"
    used_xfade = False
    if cartoon_transitions and 2 <= len(ordered_clips) <= 10:
        used_xfade = _merge_clips_with_cartoon_xfade(ordered_clips, merged_path, ffmpeg_bin)

    if not used_xfade:
        concat_list_path = work_dir / "concat_list.txt"
        lines = []
        for clip in ordered_clips:
            escaped = clip.resolve().as_posix().replace("'", "'\\''")
            lines.append(f"file '{escaped}'")
        concat_list_path.write_text("\n".join(lines), encoding="utf-8")

        concat_cmd = [
            ffmpeg_bin,
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_list_path),
            "-c",
            "copy",
            str(merged_path),
        ]
        res = subprocess.run(concat_cmd, capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"שגיאת FFmpeg באיחוד הקליפים: {res.stderr[-600:]}")

    if resolved_bg_music is not None and resolved_bg_music.exists() and resolved_bg_music.stat().st_size > 0:
        total_duration = probe_media_duration(merged_path)
        fade_start = max(0.0, total_duration - 2.0)
        bg_vol = "0.24" if is_procedural else "0.10"
        if auto_duck:
            audio_filter = (
                "[0:a]asplit=2[v_main][v_sc];"
                f"[1:a]aresample=44100,aformat=channel_layouts=stereo,volume={bg_vol},"
                f"afade=t=in:st=0:d=1.2,afade=t=out:st={fade_start:.2f}:d=2.0[bg_raw];"
                "[bg_raw][v_sc]sidechaincompress=threshold=0.03:ratio=5:attack=40:release=420[bg_ducked];"
                "[v_main][bg_ducked]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[aout]"
            )
        else:
            audio_filter = (
                f"[1:a]volume={bg_vol},afade=t=out:st={fade_start:.2f}:d=2.0[bg];"
                "[0:a][bg]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[aout]"
            )
        mix_cmd = [
            ffmpeg_bin,
            "-y",
            "-i",
            str(merged_path),
            "-stream_loop",
            "-1",
            "-i",
            str(resolved_bg_music),
            "-filter_complex",
            audio_filter,
            "-map",
            "0:v:0",
            "-map",
            "[aout]",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-ar",
            "44100",
            "-ac",
            "2",
            "-b:a",
            "160k",
            "-shortest",
            "-movflags",
            "+faststart",
            str(output_path),
        ]
        mix_res = subprocess.run(mix_cmd, capture_output=True, text=True)
        if mix_res.returncode != 0:
            raise RuntimeError(f"שגיאת FFmpeg במיקס מוזיקת רקע: {mix_res.stderr[-600:]}")
    else:
        shutil.move(str(merged_path), str(output_path))

    return output_path


def create_vertical_short_from_episode(
    source_video_path: Path,
    episode_title: str,
    output_path: Path,
    max_duration: float = 36.0,
    start_seconds: Optional[float] = None,
) -> Path:
    """Create a 720x1280 (9:16) vertical YouTube Short highlight from a finished episode ($0).

    Uses a crisp center-framed 2D cartoon window over a soft blurred vertical pastel backdrop
    with native RTL Hebrew title & CTA badges via FFmpeg libass.
    """
    ffmpeg_bin = resolve_binary("ffmpeg")
    try:
        src_dur = probe_media_duration(source_video_path)
    except Exception:
        src_dur = max_duration

    # Skip the 3.6s intro bumper when the full episode is long enough
    start_sec = (max(0.0, min(start_seconds, max(0.0, src_dur - 0.1)))
                 if start_seconds is not None else (3.8 if src_dur > 44.0 else 0.0))
    clip_dur = max(0.1, min(max_duration, src_dur - start_sec))
    fade_out_start = max(0.2, clip_dur - 0.45)

    short_title = (episode_title or "עולם הקטנטנים").strip()
    if len(short_title) > 32:
        short_title = short_title[:31].rsplit(" ", 1)[0]
    safe_title = short_title.replace("\n", " ").replace("{", "").replace("}", "").strip()

    ass_path = output_path.with_suffix(".short.ass")
    ass_text = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "PlayResX: 720\n"
        "PlayResY: 1280\n"
        "WrapStyle: 0\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: ShortHead,Noto Sans Hebrew,44,&H00FFFFFF,&H000000FF,&H00482A14,&H80141C2E,"
        "1,0,0,0,100,100,0,0,1,5,2,8,32,32,68,177\n"
        "Style: ShortBrand,Noto Sans Hebrew,28,&H00FFE98A,&H000000FF,&H90182438,&HB0182438,"
        "1,0,0,0,100,100,0,0,3,9,0,8,32,32,140,177\n"
        "Style: ShortCta,Noto Sans Hebrew,30,&H00FFFFFF,&H000000FF,&H90182438,&HB0182438,"
        "1,0,0,0,100,100,0,0,3,10,0,2,32,32,96,177\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        f"Dialogue: 0,0:00:00.00,{_format_ass_time(min(3.2, clip_dur))},ShortHead,,0,0,0,,\u200f{safe_title}\u200f\n"
        f"Dialogue: 0,0:00:00.00,{_format_ass_time(min(3.2, clip_dur))},ShortBrand,,0,0,0,,\u200fעולם הקטנטנים\u200f\n"
        f"Dialogue: 0,{_format_ass_time(max(0.0, clip_dur - 3.0))},{_format_ass_time(clip_dur)},ShortCta,,0,0,0,,\u200fהפרק המלא מחכה בערוץ!\u200f\n"
    )
    ass_path.write_text(ass_text, encoding="utf-8")
    escaped_ass = _escape_ffmpeg_filter_path(ass_path)

    filter_complex = (
        "[0:v]split=2[bg_in][fg_in];"
        "[bg_in]scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,boxblur=16:2[bg];"
        "[fg_in]scale=960:540,crop=720:540[fg];"
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2+20,ass='{escaped_ass}',"
        f"fade=t=in:st=0:d=0.30,fade=t=out:st={fade_out_start:.2f}:d=0.45,format=yuv420p[vout];"
        f"[0:a]afade=t=in:st=0:d=0.25,afade=t=out:st={fade_out_start:.2f}:d=0.45[aout]"
    )

    cmd = [
        ffmpeg_bin,
        "-y",
        "-loglevel",
        "error",
        "-threads",
        "2",
        "-ss",
        f"{start_sec:.2f}",
        "-t",
        f"{clip_dur:.2f}",
        "-i",
        str(source_video_path),
        "-filter_complex",
        filter_complex,
        "-map",
        "[vout]",
        "-map",
        "[aout]",
        "-c:v",
        "libx264",
        "-preset",
        "superfast",
        "-crf",
        "23",
        "-pix_fmt",
        "yuv420p",
        "-r",
        str(VIDEO_FPS),
        "-c:a",
        "aac",
        "-ar",
        "44100",
        "-ac",
        "2",
        "-b:a",
        "128k",
        "-movflags",
        "+faststart",
        str(output_path),
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"שגיאת FFmpeg ביצירת YouTube Short אנכי: {res.stderr[-500:]}")
    finally:
        ass_path.unlink(missing_ok=True)
    return output_path


def apply_broadcast_mastering(
    input_video: Path,
    output_video: Path,
) -> Path:
    """Apply warm Pixar-inspired color polish + YouTube -14 LUFS loudness mastering ($0 FFmpeg)."""
    ffmpeg_bin = resolve_binary("ffmpeg")
    vf = (
        "eq=contrast=1.05:saturation=1.10:gamma=1.02,"
        "colorbalance=rs=0.02:gs=0.01:bs=-0.015:rm=0.015:bm=-0.01,"
        "vignette=PI/7,"
        "format=yuv420p"
    )
    af = "loudnorm=I=-14:TP=-1.5:LRA=11"
    cmd = [
        ffmpeg_bin,
        "-y",
        "-i",
        str(input_video),
        "-vf",
        vf,
        "-af",
        af,
        "-c:v",
        "libx264",
        "-preset",
        "superfast",
        "-crf",
        "22",
        "-pix_fmt",
        "yuv420p",
        "-threads",
        "2",
        "-c:a",
        "aac",
        "-ar",
        "44100",
        "-ac",
        "2",
        "-b:a",
        "160k",
        "-movflags",
        "+faststart",
        str(output_video),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if res.returncode != 0:
        raise RuntimeError(f"שגיאת FFmpeg במאסטרינג אולפן: {res.stderr[-500:]}")
    return output_video


def run_video_pipeline(
    job_id: str,
    topic: str,
    target_age: str,
    duration_minutes: int = 4,
    voice: str = "Sulafat",
    privacy_status: str = "private",
    auto_upload: bool = True,
    series_character_lock: bool = True,
    animation_mode: Literal["cartoon_tv", "puppet_2d", "storybook"] = "storybook",
    show_subtitles: bool = False,
    use_canva_thumbnail: bool = True,
    studio_mastering: bool = False,
    studio_tts_quality: Optional[bool] = None,
    use_lyria_music: Optional[bool] = None,
    use_omni_hero_shots: Optional[bool] = None,
    progress_callback: Optional[ProgressCallback] = None,
    storyboard_override: Optional[Storyboard] = None,
    on_complete_before_cleanup: Optional[Callable[[Path, Storyboard], Optional[dict]]] = None,
    cinematic_motion: bool = True,
) -> dict:
    """Execute the full end-to-end kids video pipeline with guaranteed /tmp cleanup."""

    def report(pct: int, message: str, extra: Optional[dict] = None) -> None:
        if progress_callback:
            progress_callback(pct, message, extra)

    work_dir = get_work_dir(job_id)
    selected_voice = normalize_voice(voice)
    use_cartoon_tv = animation_mode == "cartoon_tv"
    use_puppet = animation_mode == "puppet_2d"
    use_bg_only = use_cartoon_tv or use_puppet
    logger.info("Starting job %s in work_dir=%s (voice=%s, mode=%s)", job_id, work_dir, selected_voice, animation_mode)

    try:
        genai_client = _create_genai_client()
        tts_client = _create_genai_tts_client()

        # 1. Storyboard
        if storyboard_override is not None:
            storyboard = storyboard_override
            report(10, f"נטען תסריט מוכן עם {len(storyboard.scenes)} סצנות.", None)
        else:
            report(5, "מייצר תסריט ו-Storyboard בעברית באמצעות Gemini...", None)
            storyboard = generate_storyboard(
                topic=topic,
                target_age=target_age,
                duration_minutes=duration_minutes,
                client=genai_client,
                series_character_lock=series_character_lock,
                background_only_images=use_bg_only,
                cartoon_dialogue_mode=use_cartoon_tv,
            )
            report(
                15,
                f"התסריט מוכן: \"{storyboard.youtube_title}\" ({len(storyboard.scenes)} סצנות).",
                {
                    "youtube_title": storyboard.youtube_title,
                    "scene_count": len(storyboard.scenes),
                },
            )

        youtube_description = (storyboard.youtube_description or "").strip()

        # 2. Main character reference image (used in storybook mode; cartoon_tv & puppet_2d animate 2D rigs directly)
        char_ref_path = work_dir / "character_ref.jpg"
        if use_cartoon_tv:
            report(18, "מכין מנוע סדרה מצוירת 2D (דיאלוג מרובה דמויות + ריג מפרקי + חיתוכי מצלמה + SFX)...", None)
            char_provider = "cartoon_tv"
        elif use_puppet:
            report(18, "מכין מנוע אנימציה דו-ממדית (דמות מונפשת + ליפ-סינק בעברית + כתוביות)...", None)
            char_provider = "puppet_2d"
        elif series_character_lock and CHARACTER_MASTER_REF_PATH.exists() and CHARACTER_MASTER_REF_PATH.stat().st_size > 0:
            report(
                18,
                f"טוען את תמונת המאסטר הקבועה של {SERIES_NAME_HE} (assets/world_kids_character_master.jpg)...",
                None,
            )
            shutil.copy2(CHARACTER_MASTER_REF_PATH, char_ref_path)
            char_provider = "master_ref"
            logger.info("Loaded permanent series master reference from %s", CHARACTER_MASTER_REF_PATH)
        else:
            report(18, "מייצר תמונת רפרנס לדמות הראשית (character_ref.jpg)...", None)
            char_provider = generate_image_with_fallback(
                prompt=(
                    "Character sheet portrait of the main hero standing cheerfully in a "
                    "bright soft storybook meadow, clear full face and outfit details"
                ),
                output_path=char_ref_path,
                reference_image_path=None,
                character_anchor=storyboard.character_visual_anchor_en,
                client=genai_client,
                seed=1001,
            )
            logger.info("Character reference generated via %s", char_provider)

        # 3. Per-scene illustration, Hebrew narration, and FFmpeg clip
        total_scenes = len(storyboard.scenes)
        clip_paths: list[Path] = []
        first_scene_image: Optional[Path] = None
        image_providers_used: set[str] = {char_provider}
        background_cache: dict[tuple[str, str], tuple[Path, str]] = {}

        def _prepare_cartoon_scene_assets(idx: int, scene: Scene) -> dict:
            """Fetch background image + synthesize multi-voice TTS + SFX mix (safe to prefetch 1 scene ahead)."""
            base_pct = 20 + int(((idx - 1) / max(1, total_scenes)) * 62)
            report(
                base_pct,
                f"סצנה {idx}/{total_scenes}: מייצר רקע 2D מצויר 16:9...",
                {"current_scene": idx, "total_scenes": total_scenes},
            )
            scene_img_path = work_dir / f"scene_{idx:03d}.jpg"
            scene_prompt = (
                f"{scene.image_prompt_en}. {CHARACTER_ANCHOR_2D_TV_EN} "
                "Empty clean 2D animated TV background stage with open foreground floor space, "
                "no people, no characters, no animals, no text."
            )
            if cinematic_motion:
                direction = scene.cinematic_direction
                if direction.continuity_note_en:
                    scene_prompt += f' Continuity guidance: {direction.continuity_note_en}.'
                if direction.focus_anchor_en:
                    scene_prompt += (
                        f' Story focus: {direction.focus_anchor_en}. '
                        'Keep the focal detail readable; omit people in background-only scenes.'
                    )

            background_key = (scene.background_id.strip(), scene.setting_time)
            cached = background_cache.get(background_key) if background_key[0] else None
            if cached:
                shutil.copyfile(cached[0], scene_img_path)
                provider = cached[1]
            else:
                provider = generate_image_with_fallback(
                    prompt=scene_prompt,
                    output_path=scene_img_path,
                    reference_image_path=None,
                    character_anchor="",
                    client=genai_client,
                    seed=2000 + idx,
                )
                if background_key[0]:
                    background_cache[background_key] = (scene_img_path, provider)

            beats = list(scene.dialogue_beats or [])
            if not beats:
                beats = [
                    DialogueBeat(
                        speaker="hero",
                        text_he=scene.narration_he,
                        emotion="happy",
                        action="wave" if idx == 1 else "idle",
                        camera_shot="wide" if idx == 1 else "two_shot",
                        sfx="chime" if idx == 1 else "none",
                    )
                ]

            report(
                min(84, base_pct + 1),
                f"סצנה {idx}/{total_scenes}: מפיק דיאלוג עברי מרובה-קולות ({len(beats)} שורות) + SFX...",
                {"current_scene": idx, "total_scenes": total_scenes},
            )
            beat_audio_paths: list[Path] = []
            beat_durations: list[float] = []
            beat_sfx_list: list[SfxKind] = []
            for b_idx, beat in enumerate(beats, start=1):
                b_voice = get_cast_voice(beat.speaker, fallback_voice=selected_voice)
                b_style = get_cast_speech_style(beat.speaker, beat.emotion)
                b_wav = work_dir / f"scene_{idx:03d}_beat_{b_idx:02d}.wav"
                report(
                    min(84, base_pct + 1),
                    f"סצנה {idx}/{total_scenes}: מפיק קול שורה {b_idx}/{len(beats)} ({b_voice})...",
                    {"current_scene": idx, "total_scenes": total_scenes},
                )
                b_dur = generate_scene_narration(
                    text_he=beat.text_he,
                    voice=b_voice,
                    output_path=b_wav,
                    client=tts_client,
                    style_override=b_style,
                    studio_tts_quality=studio_tts_quality,
                )
                beat_audio_paths.append(b_wav)
                beat_durations.append(b_dur)
                cue = scene.cinematic_direction.music_cue
                accent = 'chime' if cue == 'reveal' else 'sparkle' if cue == 'resolve' else 'none'
                beat_sfx_list.append(accent if cinematic_motion and b_idx == 1 and beat.sfx == 'none' else beat.sfx)

            scene_audio_path = work_dir / f"scene_{idx:03d}_mixed.wav"
            ffmpeg_bin_local = resolve_binary("ffmpeg")
            _, beat_intervals, total_scene_dur = build_scene_dialogue_audio(
                beat_audio_paths=beat_audio_paths,
                beat_durations=beat_durations,
                beat_sfx=beat_sfx_list,
                output_wav_path=scene_audio_path,
                work_dir=work_dir,
                ffmpeg_bin=ffmpeg_bin_local,
                beat_speakers=[beat.speaker for beat in beats],
                beat_emotions=[beat.emotion for beat in beats],
            )
            timed_beats = [
                TimedBeat(
                    speaker=beat.speaker,
                    text_he=beat.text_he,
                    emotion=beat.emotion,
                    action=beat.action,
                    camera_shot=beat.camera_shot,
                    start_sec=start_s,
                    end_sec=end_s,
                )
                for beat, (start_s, end_s) in zip(beats, beat_intervals)
            ]
            return {
                "scene_img_path": scene_img_path,
                "provider": provider,
                "scene_audio_path": scene_audio_path,
                "total_scene_dur": total_scene_dur,
                "timed_beats": timed_beats,
                "ffmpeg_bin": ffmpeg_bin_local,
            }

        if use_cartoon_tv and storyboard.scenes:
            # Overlap network I/O (Gemini Image + TTS) of scene N+1 with CPU rendering of scene N
            with ThreadPoolExecutor(max_workers=1) as prefetch_pool:
                next_future = prefetch_pool.submit(_prepare_cartoon_scene_assets, 1, storyboard.scenes[0])
                for idx, scene in enumerate(storyboard.scenes, start=1):
                    prepared = next_future.result()
                    if idx < total_scenes:
                        next_future = prefetch_pool.submit(
                            _prepare_cartoon_scene_assets, idx + 1, storyboard.scenes[idx]
                        )

                    scene_img_path = prepared["scene_img_path"]
                    image_providers_used.add(prepared["provider"])
                    timed_beats = prepared["timed_beats"]
                    total_scene_dur = prepared["total_scene_dur"]
                    ffmpeg_bin = prepared["ffmpeg_bin"]

                    base_pct = 20 + int(((idx - 1) / max(1, total_scenes)) * 62)
                    report(
                        min(85, base_pct + 2),
                        f"סצנה {idx}/{total_scenes}: מרנדר אנימציית סדרה 2D ({total_scene_dur:.1f} שנ', {len(timed_beats)} שוטים)...",
                        {"current_scene": idx, "total_scenes": total_scenes},
                    )
                    scene_clip_path = work_dir / f"scene_{idx:03d}.mp4"
                    create_cartoon_tv_scene_clip(
                        background_image_path=scene_img_path,
                        audio_path=prepared["scene_audio_path"],
                        total_duration=total_scene_dur,
                        timed_beats=timed_beats,
                        output_path=scene_clip_path,
                        scene_number=idx,
                        ffmpeg_bin=ffmpeg_bin,
                        setting_time=scene.setting_time,
                        image_prompt_en=scene.image_prompt_en,
                        show_subtitles=show_subtitles,
                        cinematic_motion=cinematic_motion,
                        cinematic_move=scene.cinematic_direction.camera_move,
                    )
                    if idx == 1:
                        co_star: SpeakerId = next(
                            (b.speaker for b in timed_beats if b.speaker in ("mom", "dad", "friend", "grandma", "guide")),
                            "dad",
                        )
                        thumb_path = work_dir / "episode_thumbnail.jpg"
                        first_scene_image = generate_episode_thumbnail(
                            background_image_path=scene_img_path,
                            episode_title=storyboard.youtube_title,
                            output_path=thumb_path,
                            ffmpeg_bin=ffmpeg_bin,
                            co_star=co_star,
                        )
                    clip_paths.append(scene_clip_path)
        else:
            for idx, scene in enumerate(storyboard.scenes, start=1):
                base_pct = 20 + int(((idx - 1) / max(1, total_scenes)) * 62)
                report(
                    base_pct,
                    f"סצנה {idx}/{total_scenes}: מייצר {'רקע סצנה' if use_puppet else 'איור'} 16:9...",
                    {"current_scene": idx, "total_scenes": total_scenes},
                )

                scene_img_path = work_dir / f"scene_{idx:03d}.jpg"
                if use_puppet:
                    scene_prompt = (
                        f"{scene.image_prompt_en}. Empty scenic storybook background with open space in the foreground, "
                        "no people, no characters, no animals, calm pastel lighting"
                    )
                else:
                    scene_prompt = scene.image_prompt_en

                if cinematic_motion:
                    direction = scene.cinematic_direction
                    if direction.continuity_note_en:
                        scene_prompt += f' Continuity guidance: {direction.continuity_note_en}.'
                    if direction.focus_anchor_en:
                        scene_prompt += (
                            f' Story focus: {direction.focus_anchor_en}. '
                            'Keep the focal detail readable; omit people in background-only scenes.'
                        )

                provider = generate_image_with_fallback(
                    prompt=scene_prompt,
                    output_path=scene_img_path,
                    reference_image_path=None if use_bg_only else char_ref_path,
                    character_anchor="" if use_bg_only else storyboard.character_visual_anchor_en,
                    client=genai_client,
                    seed=2000 + idx,
                )
                image_providers_used.add(provider)
                if idx == 1:
                    first_scene_image = (
                        CHARACTER_MASTER_REF_PATH
                        if (use_bg_only and CHARACTER_MASTER_REF_PATH.is_file())
                        else scene_img_path
                    )

                scene_clip_path = work_dir / f"scene_{idx:03d}.mp4"
                report(
                    min(84, base_pct + 1),
                    f"סצנה {idx}/{total_scenes}: מפיק קריינות בעברית ב-Gemini TTS ({selected_voice})...",
                    {"current_scene": idx, "total_scenes": total_scenes},
                )
                scene_audio_path = work_dir / f"scene_{idx:03d}.wav"
                audio_duration = generate_scene_narration(
                    text_he=scene.narration_he,
                    voice=selected_voice,
                    output_path=scene_audio_path,
                    client=tts_client,
                    studio_tts_quality=studio_tts_quality,
                )

                report(
                    min(85, base_pct + 2),
                    f"סצנה {idx}/{total_scenes}: מרנדר {'אנימציית דמות + ליפ-סינק' if use_puppet else 'קליפ וידאו'} ({audio_duration:.1f} שנ' + 0.45 שנ')...",
                    {"current_scene": idx, "total_scenes": total_scenes},
                )
                if use_puppet:
                    create_puppet_scene_clip(
                        background_image_path=scene_img_path,
                        audio_path=scene_audio_path,
                        audio_duration=audio_duration,
                        narration_he=scene.narration_he,
                        image_prompt_en=scene.image_prompt_en,
                        output_path=scene_clip_path,
                        scene_number=idx,
                        ffmpeg_bin=resolve_binary("ffmpeg"),
                        cinematic_motion=cinematic_motion,
                    )
                else:
                    omni_enabled = (
                        use_omni_hero_shots
                        if use_omni_hero_shots is not None
                        else os.getenv("ENABLE_OMNI_HERO_SHOTS", "false").strip().lower() == "true"
                    )
                    is_hero_scene = idx in (1, max(1, total_scenes - 1))
                    rendered_omni = False
                    if omni_enabled and is_hero_scene:
                        try:
                            report(
                                min(85, base_pct + 2),
                                f"סצנה {idx}/{total_scenes}: מנפיש Hero Shot חי ב-Gemini Omni 1.2 Flash...",
                                {"current_scene": idx, "total_scenes": total_scenes},
                            )
                            omni_raw = work_dir / f"omni_raw_{idx:03d}.mp4"
                            refs = [char_ref_path] if char_ref_path and char_ref_path.is_file() else []
                            generate_omni_hero_clip(
                                prompt=scene.image_prompt_en,
                                output_path=omni_raw,
                                first_frame_path=scene_img_path,
                                reference_image_paths=refs,
                                duration_seconds=min(10, max(4, int(round(audio_duration + 0.6)))),
                                resolution="720p",
                                client=genai_client,
                            )
                            create_animated_scene_clip(
                                video_path=omni_raw,
                                audio_path=scene_audio_path,
                                audio_duration=audio_duration,
                                output_path=scene_clip_path,
                            )
                            rendered_omni = True
                        except Exception as omni_exc:
                            logger.warning(
                                "Omni 1.2 Flash hero shot failed on scene %d (%s); falling back to $0 clip.",
                                idx,
                                omni_exc,
                            )
                    if not rendered_omni:
                        create_scene_clip(
                            image_path=scene_img_path,
                            audio_path=scene_audio_path,
                            audio_duration=audio_duration,
                            output_path=scene_clip_path,
                            scene_number=idx,
                            cinematic_motion=cinematic_motion,
                            cinematic_move=scene.cinematic_direction.camera_move,
                        )
                clip_paths.append(scene_clip_path)

        # 4. Optional animated TV intro/outro bumpers + concat & ducked background music mix
        intro_override: Optional[Path] = None
        outro_override: Optional[Path] = None
        if use_cartoon_tv:
            ffmpeg_bin = resolve_binary("ffmpeg")
            if not (SERIES_INTRO_PATH.exists() and SERIES_INTRO_PATH.stat().st_size > 0):
                report(84, "מרנדר פתיח סדרה מונפש עם ג'ינגל מקורי...", None)
                intro_override = create_series_bumper_clip(
                    kind="intro",
                    episode_title=storyboard.youtube_title,
                    output_path=work_dir / "tv_intro.mp4",
                    work_dir=work_dir,
                    ffmpeg_bin=ffmpeg_bin,
                )
            if not (SERIES_OUTRO_PATH.exists() and SERIES_OUTRO_PATH.stat().st_size > 0):
                report(85, "מרנדר סגיר סדרה מונפש...", None)
                outro_override = create_series_bumper_clip(
                    kind="outro",
                    episode_title=storyboard.youtube_title,
                    output_path=work_dir / "tv_outro.mp4",
                    work_dir=work_dir,
                    ffmpeg_bin=ffmpeg_bin,
                )

        episode_mood = infer_episode_music_mood(storyboard.youtube_title, topic)
        lyria_enabled = (
            use_lyria_music
            if use_lyria_music is not None
            else os.getenv("ENABLE_LYRIA_MUSIC", "false").strip().lower() == "true"
        )
        effective_bg_music: Optional[Path] = None
        if lyria_enabled:
            try:
                report(85, f"מפיק פסקול מקורי מותאם לפרק ב-Lyria 3.5 ({episode_mood})...", None)
                effective_bg_music = generate_lyria_music(
                    output_path=work_dir / "lyria_bg_music.mp3",
                    mood=episode_mood,
                    output_format="mp3",
                    client=genai_client,
                )
            except Exception as lyria_exc:
                logger.warning("Lyria 3.5 episode music failed (%s); falling back to $0 soundtrack.", lyria_exc)
                effective_bg_music = None

        report(86, f"מאחד את כל הסצנות ומוסיף מוזיקת רקע ({episode_mood}) עם הנמכה אוטומטית בדיבור...", None)
        final_video_path = work_dir / "final_video.mp4"
        concat_and_mix_video(
            clip_paths=clip_paths,
            work_dir=work_dir,
            output_path=final_video_path,
            bg_music_path=effective_bg_music,
            use_procedural_bed=(use_cartoon_tv or cinematic_motion) and effective_bg_music is None,
            auto_duck=use_cartoon_tv or cinematic_motion or effective_bg_music is not None,
            intro_clip_override=intro_override,
            outro_clip_override=outro_override,
            music_mood=episode_mood,
            # Dialogue scenes use clean cuts. Overlapping audio crossfades can
            # obscure speech and shift the scene boundaries used by Shorts.
            cartoon_transitions=False,
            cinematic_transitions=cinematic_motion,
        )

        mastering_applied = False
        if studio_mastering:
            try:
                report(87, "מבצע מאסטרינג אולפן אוטומטי (צבע חמים + סאונד -14 LUFS)...", None)
                mastered_path = work_dir / "final_video_mastered.mp4"
                apply_broadcast_mastering(final_video_path, mastered_path)
                shutil.move(str(mastered_path), str(final_video_path))
                mastering_applied = True
            except Exception as master_exc:
                logger.warning("Studio mastering failed for job %s (%s); keeping raw final MP4.", job_id, master_exc)

        final_duration = probe_media_duration(final_video_path)
        final_size_mb = round(final_video_path.stat().st_size / (1024 * 1024), 2)

        if use_cartoon_tv:
            try:
                report(88, "מייצר אוטומטית YouTube Short אנכי (9:16) לקידום הפרק...", None)
                highlight = None
                try:
                    intro_path = SERIES_INTRO_PATH if SERIES_INTRO_PATH.is_file() else intro_override
                    intro_duration = probe_media_duration(intro_path) if intro_path and intro_path.is_file() else 0.0
                    highlight = select_highlight(
                        storyboard.scenes, [probe_media_duration(path) for path in clip_paths],
                        intro_seconds=intro_duration,
                    )
                except Exception as selection_exc:
                    logger.info("Short scene selection unavailable: %s", selection_exc)
                create_vertical_short_from_episode(
                    source_video_path=final_video_path,
                    episode_title=storyboard.youtube_title,
                    output_path=work_dir / "final_short_9x16.mp4",
                    **({"start_seconds": highlight[0], "max_duration": highlight[1]} if highlight else {}),
                )
            except Exception as short_exc:
                logger.warning("Could not generate vertical Short for job %s: %s", job_id, short_exc)

        # Ensure episode_thumbnail.jpg exists for all modes & optionally upgrade via Canva Brand Template
        thumbnail_provider = "cartoon_tv" if use_cartoon_tv else "scene_image"
        thumb_path = work_dir / "episode_thumbnail.jpg"
        if first_scene_image and first_scene_image.is_file():
            if first_scene_image.resolve() != thumb_path.resolve() and not thumb_path.is_file():
                shutil.copy2(first_scene_image, thumb_path)
                first_scene_image = thumb_path

            if use_canva_thumbnail and get_canva_readiness().get("api_ready"):
                try:
                    report(89, "מעצב Thumbnail ממותג אוטומטית דרך תבנית Canva...", None)
                    first_scene_image = generate_thumbnail_via_canva(
                        scene_image_path=first_scene_image,
                        title_he=storyboard.youtube_title,
                        output_path=thumb_path,
                    )
                    thumbnail_provider = "canva"
                except Exception as canva_exc:
                    logger.warning(
                        "Canva thumbnail autofill failed for job %s (%s); keeping local thumbnail.",
                        job_id,
                        canva_exc,
                    )

        completion_metadata: dict = {}
        if on_complete_before_cleanup:
            completion_metadata = on_complete_before_cleanup(final_video_path, storyboard) or {}

        result: dict = {
            "job_id": job_id,
            "animation_mode": animation_mode,
            "cinematic_motion": cinematic_motion,
            "youtube_title": storyboard.youtube_title,
            "youtube_description": youtube_description,
            "tags": storyboard.tags,
            "scene_count": total_scenes,
            "duration_seconds": round(final_duration, 2),
            "file_size_mb": final_size_mb,
            "image_providers": sorted(image_providers_used),
            "image_provider_mode": image_provider_mode,
            "tts_provider": "gemini-tts" if selected_tts_provider == "gemini" else "piper-he-noa",
            "video_engine": video_engine,
            "video_providers_planned": sorted({entry["video_provider"] for entry in scene_entries}),
            "voice": actual_voice_label,
            "bg_music_applied": is_bg_music_ready() or effective_bg_music is not None,
            "studio_mastering_applied": mastering_applied,
            "thumbnail_provider": thumbnail_provider,
            "uploaded": False,
            "upload_blocked_reason": None,
            "youtube_url": None,
            "video_id": None,
            "thumbnail_uploaded": False,
            "thumbnail_warning": None,
        }
        result.update(completion_metadata)

        # 5. Optional YouTube upload (fail-closed if unapproved Pollinations fallback was used)
        if auto_upload:
            if "pollinations" in image_providers_used and not is_provider_approved_for_upload(
                "image_generation", "pollinations"
            ):
                blocked_reason = (
                    "העלאה ליוטיוב נחסמה: חלק מהאיורים הופקו דרך Pollinations (Fallback) "
                    "ואין עבורו אישור רישיון מסחרי ב-content_rights_manifest.json. "
                    "הסרטון זמין להורדה כטיוטה בלבד."
                )
                logger.warning("Blocked YouTube upload for job %s: unapproved Pollinations fallback", job_id)
                result["upload_blocked_reason"] = blocked_reason
                report(100, "הסרטון נוצר להורדה בלבד — ההעלאה ליוטיוב נחסמה (Fallback ל-Pollinations).", result)
            else:
                report(91, "מעלה את הסרטון ליוטיוב (Resumable Upload)...", None)

                def on_upload_progress(upload_pct: int) -> None:
                    mapped = 91 + int(upload_pct * 0.08)
                    report(min(99, mapped), f"מעלה ליוטיוב... {upload_pct}%", None)

                upload_info = upload_video_to_youtube(
                    video_path=final_video_path,
                    title=storyboard.youtube_title,
                    description=storyboard.youtube_description,
                    tags=storyboard.tags,
                    privacy_status=privacy_status,
                    thumbnail_path=first_scene_image,
                    progress_callback=on_upload_progress,
                )
                result.update(
                    {
                        "uploaded": True,
                        "video_id": upload_info["video_id"],
                        "youtube_url": upload_info["video_url"],
                        "thumbnail_uploaded": upload_info["thumbnail_uploaded"],
                        "thumbnail_warning": upload_info["thumbnail_warning"],
                    }
                )
                report(100, "הסרטון נוצר ופורסם בהצלחה ביוטיוב!", result)
        else:
            report(100, "הסרטון נוצר בהצלחה (ללא העלאה ליוטיוב).", result)

        return result
    finally:
        # Strict disk cleanup per GEMINI.md — always wipe /tmp/{job_id}
        shutil.rmtree(work_dir, ignore_errors=True)
        logger.info("Cleaned up temporary directory %s", work_dir)


def _default_motion_prompt(scene: Scene) -> str:
    """Return a clean 1-sentence English Image-to-Video animation prompt for a scene."""
    if scene.motion_prompt_en and scene.motion_prompt_en.strip():
        return scene.motion_prompt_en.strip()
    return (
        f"Gentle 3D children's storybook animation: subtle blinking, warm smile, "
        f"soft breathing and calm ambient motion matching: {scene.image_prompt_en[:160]}. "
        "Smooth camera drift, no text, no abrupt cuts."
    )


def _create_procedural_environment_keyframe(
    output_path: Path,
    scene_number: int,
    setting_time: str,
    image_prompt_en: str = "",
) -> Path:
    """Draw a character-free 16:9 meadow cutaway locally, with no image API call."""
    rng = random.Random(3000 + scene_number)
    width, height = VIDEO_WIDTH, VIDEO_HEIGHT
    if setting_time == "sunset":
        top, bottom = (74, 55, 119), (245, 158, 112)
        far_hill, near_hill, ground = (91, 111, 91), (53, 91, 67), (42, 78, 54)
        moon_color = (255, 225, 172)
    else:
        top, bottom = (12, 21, 54), (48, 69, 103)
        far_hill, near_hill, ground = (43, 72, 73), (29, 58, 56), (19, 48, 43)
        moon_color = (238, 237, 215)

    image = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(image)
    for y in range(height):
        t = y / max(1, height - 1)
        color = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
        draw.line((0, y, width, y), fill=color)

    is_night = setting_time == "night"
    if is_night:
        for _ in range(58):
            x = rng.randint(18, width - 18)
            y = rng.randint(18, 365)
            radius = rng.choice((1, 1, 2, 2, 3))
            star = rng.choice(((245, 242, 214), (204, 224, 245), (255, 232, 183)))
            draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=star)

    moon_x = int(width * (0.76 if scene_number % 2 else 0.22))
    moon_y = int(height * 0.22)
    moon_r = 43 if is_night else 31
    draw.ellipse((moon_x - moon_r - 9, moon_y - moon_r - 9, moon_x + moon_r + 9, moon_y + moon_r + 9), fill=(94, 111, 143) if is_night else (210, 137, 107))
    draw.ellipse((moon_x - moon_r, moon_y - moon_r, moon_x + moon_r, moon_y + moon_r), fill=moon_color)

    # Soft layered hills and meadow.
    draw.polygon([(0, 470), (180, 405), (355, 470), (560, 410), (760, 468), (990, 390), (1280, 450), (1280, 720), (0, 720)], fill=far_hill)
    draw.polygon([(0, 545), (230, 490), (440, 550), (700, 470), (920, 535), (1110, 475), (1280, 520), (1280, 720), (0, 720)], fill=near_hill)
    draw.rectangle((0, 590, width, height), fill=ground)
    draw.polygon([(535, 720), (625, 720), (684, 585), (650, 540), (620, 585)], fill=(105, 99, 78) if is_night else (171, 143, 102))

    # Rounded tree silhouettes along the horizon.
    for x, scale in ((70, 1.0), (210, 0.72), (1040, 0.85), (1190, 1.08)):
        trunk_w = int(15 * scale)
        trunk_h = int(86 * scale)
        base_y = 515 + rng.randint(-12, 12)
        trunk = (66, 57, 49) if is_night else (103, 76, 53)
        canopy = (22, 48, 51) if is_night else (42, 83, 58)
        draw.rectangle((x - trunk_w // 2, base_y - trunk_h, x + trunk_w // 2, base_y), fill=trunk)
        for dx, dy, r in ((0, -trunk_h, 40), (-23, -trunk_h + 18, 29), (24, -trunk_h + 16, 31)):
            radius = int(r * scale)
            center_x = int(x + dx * scale)
            center_y = int(base_y - trunk_h + dy * scale)
            draw.ellipse(
                (center_x - radius, center_y - radius, center_x + radius, center_y + radius),
                fill=canopy,
            )

    # Grass strokes, fireflies and flowers are deterministic per scene.
    grass_color = (83, 121, 77) if is_night else (107, 142, 79)
    for _ in range(210):
        x = rng.randint(0, width - 1)
        y = rng.randint(600, height - 2)
        draw.line((x, y, x + rng.randint(-5, 5), y - rng.randint(5, 18)), fill=grass_color, width=2)

    prompt = image_prompt_en.lower()
    if "firefly" in prompt or "fireflies" in prompt:
        for _ in range(18):
            x = rng.randint(60, width - 60)
            y = rng.randint(450, 640)
            draw.ellipse((x - 4, y - 4, x + 4, y + 4), fill=(255, 224, 139))
            draw.ellipse((x - 9, y - 9, x + 9, y + 9), outline=(142, 131, 86), width=1)
    if "flower" in prompt or "flowers" in prompt:
        for _ in range(22):
            x = rng.randint(25, width - 25)
            y = rng.randint(630, height - 10)
            draw.ellipse((x - 5, y - 5, x + 5, y + 5), fill=(245, 215, 179))
            draw.ellipse((x - 2, y - 2, x + 2, y + 2), fill=(244, 187, 91))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(output_path, format="JPEG", quality=92, optimize=True)
    return output_path


def _create_reused_scene_keyframe(
    master_image_path: Path,
    output_path: Path,
    scene_number: int,
    setting_time: str,
) -> Path:
    """Create a zero-cost scene keyframe by reusing the approved series master image.

    A subtle deterministic crop and time-of-day grade gives the I2V model a
    stable character reference without silently calling another image API.
    """
    with Image.open(master_image_path) as source:
        image = source.convert("RGB")
        width, height = image.size
        zoom = 1.0 + (scene_number % 4) * 0.025
        crop_w = max(1, int(width / zoom))
        crop_h = max(1, int(height / zoom))
        center_x = 0.46 + (scene_number % 3) * 0.04
        center_y = 0.48 + (scene_number % 2) * 0.025
        left = max(0, min(width - crop_w, int(width * center_x - crop_w / 2)))
        top = max(0, min(height - crop_h, int(height * center_y - crop_h / 2)))
        image = image.crop((left, top, left + crop_w, top + crop_h))
        image = image.resize((VIDEO_WIDTH, VIDEO_HEIGHT), Image.Resampling.LANCZOS)

        if setting_time == "night":
            tint = Image.new("RGBA", image.size, (28, 42, 94, 58))
            image = Image.alpha_composite(image.convert("RGBA"), tint).convert("RGB")
        elif setting_time == "sunset":
            tint = Image.new("RGBA", image.size, (255, 142, 82, 34))
            image = Image.alpha_composite(image.convert("RGBA"), tint).convert("RGB")
        elif setting_time == "morning":
            image = ImageEnhance.Brightness(image).enhance(1.035)
            image = ImageEnhance.Color(image).enhance(1.04)

        output_path.parent.mkdir(parents=True, exist_ok=True)
        image.save(output_path, format="JPEG", quality=92, optimize=True)
    return output_path


def run_animation_kit_pipeline(
    job_id: str,
    topic: str,
    target_age: str,
    duration_minutes: int = 3,
    voice: str = "Sulafat",
    series_character_lock: bool = True,
    scene_count_override: Optional[int] = None,
    video_engine: Literal["hybrid", "ltx", "cogvideox"] = "hybrid",
    tts_provider: Optional[str] = None,
    progress_callback: Optional[ProgressCallback] = None,
    storyboard_override: Optional[Storyboard] = None,
    on_kit_ready_before_cleanup: Optional[Callable[[Path, Path, dict], Optional[dict]]] = None,
) -> dict:
    """Generate an Animation Kit (images + Hebrew WAV narration + I2V prompts ZIP) without FFmpeg."""

    def report(pct: int, message: str, extra: Optional[dict] = None) -> None:
        if progress_callback:
            progress_callback(pct, message, extra)

    work_dir = get_work_dir(job_id)
    selected_voice = normalize_voice(voice)
    selected_tts_provider = "gemini"
    actual_voice_label = selected_voice
    logger.info("Starting animation kit job %s in work_dir=%s", job_id, work_dir)

    try:
        selected_tts_provider = resolve_animation_kit_tts_provider(preferred=tts_provider)
        actual_voice_label = selected_voice if selected_tts_provider == "gemini" else "Noa (Piper Hebrew)"
        logger.info("Animation kit TTS provider resolved to %s.", selected_tts_provider)
        needs_gemini_text = storyboard_override is None
        image_provider_mode = os.getenv("KAGGLE_IMAGE_PROVIDER", "local_reuse").strip().lower()
        if image_provider_mode not in ("local_reuse", "external"):
            raise ValueError(f"Unsupported KAGGLE_IMAGE_PROVIDER: {image_provider_mode}")
        needs_gemini_image = (
            image_provider_mode == "external"
            and os.getenv("GEMINI_IMAGE_FALLBACK_ENABLED", "false").strip().lower() == "true"
        )
        genai_client = _create_genai_client() if (needs_gemini_text or needs_gemini_image) else None
        if needs_gemini_text and genai_client is None:
            raise RuntimeError("GEMINI_API_KEY is required for story generation when no storyboard JSON is supplied.")

        if storyboard_override is not None:
            storyboard = storyboard_override
            report(10, f"נטען תסריט מוכן עם {len(storyboard.scenes)} סצנות.", None)
        else:
            report(5, "מייצר תסריט, תיאורי איור ופרומפטים להנפשה ב-Gemini...", None)
            storyboard = generate_storyboard(
                topic=topic,
                target_age=target_age,
                duration_minutes=duration_minutes,
                scene_count_override=scene_count_override,
                client=genai_client,
                series_character_lock=series_character_lock,
                concise_animated_shots=True,
            )
            report(
                15,
                f"התסריט מוכן: \"{storyboard.youtube_title}\" ({len(storyboard.scenes)} סצנות).",
                {"youtube_title": storyboard.youtube_title, "scene_count": len(storyboard.scenes)},
            )

        char_ref_path = work_dir / "character_ref.jpg"
        if series_character_lock and CHARACTER_MASTER_REF_PATH.exists() and CHARACTER_MASTER_REF_PATH.stat().st_size > 0:
            report(18, f"טוען את תמונת המאסטר הקבועה של {SERIES_NAME_HE}...", None)
            shutil.copy2(CHARACTER_MASTER_REF_PATH, char_ref_path)
            char_provider = "master_ref"
        else:
            report(18, "מייצר תמונת רפרנס לדמות הראשית...", None)
            char_provider = generate_image_with_fallback(
                prompt="Character sheet portrait of the main hero standing cheerfully in a bright soft storybook meadow",
                output_path=char_ref_path,
                reference_image_path=None,
                character_anchor=storyboard.character_visual_anchor_en,
                client=genai_client,
                seed=1001,
            )

        total_scenes = len(storyboard.scenes)
        image_providers_used: set[str] = {char_provider}
        scene_entries: list[dict] = []
        prompt_lines: list[str] = [
            f"Kids YouTube Studio — Animation Kit ({job_id})",
            f"Title: {storyboard.youtube_title}",
            f"Voice: {actual_voice_label} ({selected_tts_provider})",
            "=" * 64,
            "Automatic hybrid mode: LTX Image-to-Video for character action + CogVideoX-2B Text-to-Video for environment-only cutaways.",
            "External services such as Invideo and Higgsfield remain manual/credit-gated; no paid generation is started by this kit.",
            "=" * 64,
            "",
        ]

        for idx, scene in enumerate(storyboard.scenes, start=1):
            base_pct = 20 + int(((idx - 1) / max(1, total_scenes)) * 70)
            report(
                base_pct,
                f"סצנה {idx}/{total_scenes}: מייצר תמונת בסיס 16:9 להנפשה...",
                {"current_scene": idx, "total_scenes": total_scenes},
            )
            scene_img_path = work_dir / f"scene_{idx:03d}.jpg"
            if image_provider_mode == "local_reuse":
                if scene.visual_role == "environment_broll":
                    _create_procedural_environment_keyframe(
                        output_path=scene_img_path,
                        scene_number=scene.scene_number,
                        setting_time=scene.setting_time,
                        image_prompt_en=scene.image_prompt_en,
                    )
                    provider = "procedural-environment"
                else:
                    _create_reused_scene_keyframe(
                        master_image_path=char_ref_path,
                        output_path=scene_img_path,
                        scene_number=scene.scene_number,
                        setting_time=scene.setting_time,
                    )
                    provider = "master-reference-reuse"
            else:
                try:
                    provider = generate_image_with_fallback(
                        prompt=scene.image_prompt_en,
                        output_path=scene_img_path,
                        reference_image_path=char_ref_path,
                        character_anchor=storyboard.character_visual_anchor_en,
                        client=genai_client,
                        seed=2000 + idx,
                    )
                except Exception as image_error:
                    if not char_ref_path.is_file():
                        raise
                    if scene.visual_role == "environment_broll":
                        _create_procedural_environment_keyframe(
                            output_path=scene_img_path,
                            scene_number=scene.scene_number,
                            setting_time=scene.setting_time,
                            image_prompt_en=scene.image_prompt_en,
                        )
                        provider = "procedural-environment"
                    else:
                        _create_reused_scene_keyframe(
                            master_image_path=char_ref_path,
                            output_path=scene_img_path,
                            scene_number=scene.scene_number,
                            setting_time=scene.setting_time,
                        )
                        provider = "master-reference-reuse"
                    logger.warning(
                        "Scene %s used a local keyframe fallback after image provider failure (%s).",
                        scene.scene_number,
                        type(image_error).__name__,
                    )
            image_providers_used.add(provider)

            report(
                min(91, base_pct + 2),
                f"סצנה {idx}/{total_scenes}: מפיק קריינות בעברית ({actual_voice_label})...",
                {"current_scene": idx, "total_scenes": total_scenes},
            )
            scene_audio_path = work_dir / f"scene_{idx:03d}.wav"
            audio_duration = generate_scene_narration(
                text_he=scene.narration_he,
                voice=selected_voice,
                output_path=scene_audio_path,
                client=genai_client if selected_tts_provider == "gemini" else None,
                provider=selected_tts_provider,
            )

            motion_prompt = _default_motion_prompt(scene)
            scene_entries.append(
                {
                    "scene_number": idx,
                    "image_file": scene_img_path.name,
                    "audio_file": scene_audio_path.name,
                    "audio_duration": round(audio_duration, 3),
                    "narration_he": scene.narration_he,
                    "image_prompt_en": scene.image_prompt_en,
                    "motion_prompt_en": motion_prompt,
                    "visual_role": scene.visual_role,
                    "video_provider": planned_video_provider(scene.model_dump()),
                    "recommended_clip_filename": f"scene_{idx:03d}.mp4",
                }
            )
            prompt_lines.extend(
                [
                    f"--- Scene {idx:03d} ({audio_duration:.1f}s narration -> save animated clip as scene_{idx:03d}.mp4) ---",
                    f"Image: images/scene_{idx:03d}.jpg",
                    f"Hebrew Narration: {scene.narration_he}",
                    f"I2V Motion Prompt: {motion_prompt}",
                    "",
                ]
            )

        youtube_description = storyboard.youtube_description.strip()
        if selected_tts_provider == "piper-he-noa":
            piper_attribution = (
                "קריינות בעברית: קול Noa מאת thewh1teagle (CC BY 4.0). "
                "מקור: https://huggingface.co/thewh1teagle/piper-he-noa | "
                "רישיון: https://creativecommons.org/licenses/by/4.0/."
            )
            if piper_attribution not in youtube_description:
                youtube_description = f"{youtube_description}\n\n{piper_attribution}"

        manifest = {
            "kit_id": job_id,
            "youtube_title": storyboard.youtube_title,
            "youtube_description": youtube_description,
            "tags": storyboard.tags,
            "voice": actual_voice_label,
            "requested_voice": selected_voice,
            "tts_provider": "gemini-tts" if selected_tts_provider == "gemini" else "piper-he-noa",
            "video_engine": video_engine,
            "video_providers_planned": sorted({entry["video_provider"] for entry in scene_entries}),
            "image_providers": sorted(image_providers_used),
            "image_provider_mode": image_provider_mode,
            "scene_count": total_scenes,
            "scenes": scene_entries,
        }
        manifest_path = work_dir / "kit_manifest.json"
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        prompts_path = work_dir / "motion_prompts.txt"
        prompts_path.write_text("\n".join(prompt_lines), encoding="utf-8")

        report(94, "אורז את ערכת ההנפשה לקובץ ZIP...", None)
        zip_path = work_dir / f"animation_kit_{job_id}.zip"
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(manifest_path, "kit_manifest.json")
            zf.write(prompts_path, "motion_prompts.txt")
            for entry in scene_entries:
                zf.write(work_dir / entry["image_file"], f"images/{entry['image_file']}")
                zf.write(work_dir / entry["audio_file"], f"audio/{entry['audio_file']}")

        extra_meta: dict = {}
        if on_kit_ready_before_cleanup:
            extra_meta = on_kit_ready_before_cleanup(work_dir, zip_path, manifest) or {}

        result = {
            "job_id": job_id,
            "kit_id": job_id,
            "mode": "animation_kit",
            "youtube_title": storyboard.youtube_title,
            "youtube_description": youtube_description,
            "scene_count": total_scenes,
            "image_providers": sorted(image_providers_used),
            "image_provider_mode": image_provider_mode,
            "tts_provider": "gemini-tts" if selected_tts_provider == "gemini" else "piper-he-noa",
            "video_engine": video_engine,
            "video_providers_planned": sorted({entry["video_provider"] for entry in scene_entries}),
            "voice": actual_voice_label,
            "requested_voice": selected_voice,
            "scenes": [
                {
                    "scene_number": e["scene_number"],
                    "audio_duration": e["audio_duration"],
                    "narration_he": e["narration_he"],
                    "motion_prompt_en": e["motion_prompt_en"],
                    "recommended_clip_filename": e["recommended_clip_filename"],
                }
                for e in scene_entries
            ],
        }
        result.update(extra_meta)
        report(100, "ערכת ההנפשה מוכנה להורדה ולהרכבה!", result)
        return result
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
        logger.info("Cleaned up temporary kit directory %s", work_dir)


def assemble_video_from_kit(
    job_id: str,
    kit_dir: Path,
    animated_clips: dict[int, Path],
    privacy_status: str = "private",
    auto_upload: bool = False,
    progress_callback: Optional[ProgressCallback] = None,
    on_complete_before_cleanup: Optional[Callable[[Path, Storyboard], Optional[dict]]] = None,
) -> dict:
    """Assemble a finished MP4 from a saved Animation Kit + uploaded animated scene MP4s."""

    def report(pct: int, message: str, extra: Optional[dict] = None) -> None:
        if progress_callback:
            progress_callback(pct, message, extra)

    manifest_path = kit_dir / "kit_manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError("ערכת ההנפשה לא נמצאה או שפג תוקפה.")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    scenes_data: list[dict] = manifest.get("scenes") or []
    if not scenes_data:
        raise RuntimeError("ערכת ההנפשה אינה מכילה סצנות.")

    work_dir = get_work_dir(job_id)
    logger.info(
        "Assembling animated episode job %s from kit %s (%d animated clips uploaded)",
        job_id,
        manifest.get("kit_id"),
        len(animated_clips),
    )

    try:
        total_scenes = len(scenes_data)
        clip_paths: list[Path] = []
        animated_scene_numbers: list[int] = []
        first_scene_image = kit_dir / scenes_data[0]["image_file"]

        for idx, entry in enumerate(scenes_data, start=1):
            scene_num = int(entry["scene_number"])
            audio_path = kit_dir / entry["audio_file"]
            image_path = kit_dir / entry["image_file"]
            audio_duration = float(entry["audio_duration"])
            scene_clip_path = work_dir / f"assembled_scene_{scene_num:03d}.mp4"
            pct = 10 + int(((idx - 1) / max(1, total_scenes)) * 74)

            uploaded_clip = animated_clips.get(scene_num)
            if uploaded_clip is not None and uploaded_clip.is_file():
                report(
                    pct,
                    f"סצנה {idx}/{total_scenes}: מסנכרן קליפ מונפש לקריינות ({audio_duration:.1f} שנ')...",
                    {"current_scene": idx, "total_scenes": total_scenes},
                )
                create_animated_scene_clip(
                    video_path=uploaded_clip,
                    audio_path=audio_path,
                    audio_duration=audio_duration,
                    output_path=scene_clip_path,
                    scene_number=scene_num,
                )
                animated_scene_numbers.append(scene_num)
            else:
                report(
                    pct,
                    f"סצנה {idx}/{total_scenes}: מרנדר סצנת ספר חי (ללא קליפ מונפש)...",
                    {"current_scene": idx, "total_scenes": total_scenes},
                )
                create_scene_clip(
                    image_path=image_path,
                    audio_path=audio_path,
                    audio_duration=audio_duration,
                    output_path=scene_clip_path,
                    scene_number=scene_num,
                )
            clip_paths.append(scene_clip_path)

        report(86, "מאחד את כל הסצנות לסרטון מונפש סופי...", None)
        final_video_path = work_dir / "final_animated_video.mp4"
        concat_and_mix_video(
            clip_paths=clip_paths,
            work_dir=work_dir,
            output_path=final_video_path,
            cinematic_transitions=True,
        )
        final_duration = probe_media_duration(final_video_path)
        final_size_mb = round(final_video_path.stat().st_size / (1024 * 1024), 2)

        dummy_storyboard = Storyboard(
            youtube_title=manifest.get("youtube_title", "עולם הקטנטנים"),
            youtube_description=manifest.get("youtube_description", ""),
            tags=list(manifest.get("tags") or []),
            character_visual_anchor_en="",
            scenes=[
                Scene(
                    scene_number=int(e["scene_number"]),
                    narration_he=e.get("narration_he", ""),
                    image_prompt_en=e.get("image_prompt_en", ""),
                    motion_prompt_en=e.get("motion_prompt_en", ""),
                )
                for e in scenes_data
            ],
        )

        completion_metadata: dict = {}
        if on_complete_before_cleanup:
            completion_metadata = on_complete_before_cleanup(final_video_path, dummy_storyboard) or {}

        image_providers_used = set(manifest.get("image_providers") or [])
        result: dict = {
            "job_id": job_id,
            "kit_id": manifest.get("kit_id"),
            "mode": "animated_assembly",
            "youtube_title": dummy_storyboard.youtube_title,
            "scene_count": total_scenes,
            "animated_scene_count": len(animated_scene_numbers),
            "animated_scenes": animated_scene_numbers,
            "duration_seconds": round(final_duration, 2),
            "file_size_mb": final_size_mb,
            "image_providers": sorted(image_providers_used),
            "tts_provider": manifest.get("tts_provider", "gemini-tts"),
            "voice": manifest.get("voice", "Sulafat"),
            "bg_music_applied": is_bg_music_ready(),
            "uploaded": False,
            "upload_blocked_reason": None,
            "youtube_url": None,
            "video_id": None,
            "thumbnail_uploaded": False,
            "thumbnail_warning": None,
        }
        result.update(completion_metadata)

        if auto_upload:
            if "pollinations" in image_providers_used and not is_provider_approved_for_upload(
                "image_generation", "pollinations"
            ):
                blocked_reason = (
                    "העלאה ליוטיוב נחסמה: חלק מהאיורים הופקו דרך Pollinations (Fallback) "
                    "ואין עבורו אישור רישיון מסחרי ב-content_rights_manifest.json. "
                    "הסרטון זמין להורדה כטיוטה בלבד."
                )
                result["upload_blocked_reason"] = blocked_reason
                report(100, "הסרטון המונפש נוצר להורדה בלבד — ההעלאה ליוטיוב נחסמה.", result)
            else:
                report(91, "מעלה את הסרטון המונפש ליוטיוב (Resumable Upload)...", None)

                def on_upload_progress(upload_pct: int) -> None:
                    mapped = 91 + int(upload_pct * 0.08)
                    report(min(99, mapped), f"מעלה ליוטיוב... {upload_pct}%", None)

                upload_info = upload_video_to_youtube(
                    video_path=final_video_path,
                    title=dummy_storyboard.youtube_title,
                    description=dummy_storyboard.youtube_description,
                    tags=dummy_storyboard.tags,
                    privacy_status=privacy_status,
                    thumbnail_path=first_scene_image if first_scene_image.is_file() else None,
                    progress_callback=on_upload_progress,
                )
                result.update(
                    {
                        "uploaded": True,
                        "video_id": upload_info["video_id"],
                        "youtube_url": upload_info["video_url"],
                        "thumbnail_uploaded": upload_info["thumbnail_uploaded"],
                        "thumbnail_warning": upload_info["thumbnail_warning"],
                    }
                )
                report(100, "הסרטון המונפש הורכב והועלה בהצלחה ליוטיוב!", result)
        else:
            report(100, "הסרטון המונפש הורכב בהצלחה וזמין להורדה!", result)

        return result
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
        for clip_path in animated_clips.values():
            try:
                clip_path.unlink(missing_ok=True)
            except OSError:
                pass
        logger.info("Cleaned up temporary assembly directory %s", work_dir)
