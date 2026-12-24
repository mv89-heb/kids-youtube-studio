"""Gemini media tools with strict account-attested zero-cost execution gates.

All generation calls require fresh model-specific $0 quota evidence. Automatic
model/provider fallback is intentionally disabled to prevent surprise billing.

CLI usage:
    python -m app.ai_media_studio theme-song --output assets/theme_song.mp3
    python -m app.ai_media_studio music --mood bedtime --output assets/bg_bedtime.mp3
    python -m app.ai_media_studio hero-clip --first-frame assets/world_kids_character_master.jpg \\
        --prompt "Cute sky-blue woodland friend waves warmly in a sunny meadow" --output hero.mp4
"""

from __future__ import annotations

import argparse
import base64
import logging
import os
import time
from pathlib import Path
from typing import Literal, Optional

from google import genai
from app.provider_entitlements import ProviderExecutionBlocked, free_quota_status, require_free_quota

logger = logging.getLogger(__name__)

LYRIA_MODEL = "lyria-3.5"
OMNI_VIDEO_MODEL = "gemini-omni-1.2-flash"
STUDIO_TTS_MODEL = "gemini-3.8-flash-tts"

MOOD_PROMPTS: dict[str, str] = {
    "playful": (
        "Warm acoustic children's TV cartoon underscore, playful pizzicato strings, soft marimba, "
        "gentle ukulele, lighthearted cheerful melody, cozy contemporary preschool television warmth, clean instrumental, "
        "no vocals, smooth loopable feel, 98 BPM."
    ),
    "wonder": (
        "Magical gentle children's storybook instrumental music, delicate celesta, warm harp arpeggios, "
        "soft woodwinds and airy strings, sense of cozy curiosity and discovery, no vocals, 86 BPM."
    ),
    "bedtime": (
        "Soothing slow children's bedtime lullaby instrumental, soft music box, warm felt piano, "
        "gentle mellow strings, peaceful sleepy twilight atmosphere, low-stimulation calm, no vocals, 64 BPM."
    ),
    "calm": (
        "Gentle reassuring children's story background music, warm acoustic guitar fingerpicking, "
        "soft glockenspiel, comforting tender mood, no vocals, 78 BPM."
    ),
    "celebrate": (
        "Joyful uplifting children's cartoon finale music, bright xylophone, happy clapping rhythm, "
        "warm acoustic guitar and cheerful flute melody, celebratory kids TV ending, no vocals, 112 BPM."
    ),
}


def _get_client() -> genai.Client:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY אינו מוגדר.")
    return genai.Client(api_key=api_key)


def _extract_audio_bytes(interaction) -> tuple[bytes, str]:
    """Extract raw audio bytes and mime type from a Lyria 3.5 Interaction response."""
    out_audio = getattr(interaction, "output_audio", None)
    if out_audio and getattr(out_audio, "data", None):
        raw = out_audio.data
        data_bytes = base64.b64decode(raw) if isinstance(raw, str) else bytes(raw)
        return data_bytes, getattr(out_audio, "mime_type", "audio/mpeg") or "audio/mpeg"

    for step in getattr(interaction, "steps", []) or []:
        for part in getattr(step, "content", []) or []:
            if getattr(part, "type", None) == "audio" and getattr(part, "data", None):
                raw = part.data
                data_bytes = base64.b64decode(raw) if isinstance(raw, str) else bytes(raw)
                return data_bytes, getattr(part, "mime_type", "audio/mpeg") or "audio/mpeg"

    raise RuntimeError("Lyria 3.5 did not return audio data.")


def _extract_video_bytes(interaction) -> bytes:
    """Extract raw MP4 video bytes from a Gemini Omni 1.2 Flash Interaction response."""
    out_video = getattr(interaction, "output_video", None)
    if out_video and getattr(out_video, "data", None):
        raw = out_video.data
        return base64.b64decode(raw) if isinstance(raw, str) else bytes(raw)

    for step in getattr(interaction, "steps", []) or []:
        for part in getattr(step, "content", []) or []:
            if getattr(part, "type", None) == "video" and getattr(part, "data", None):
                raw = part.data
                return base64.b64decode(raw) if isinstance(raw, str) else bytes(raw)

    raise RuntimeError("Gemini Omni 1.2 Flash did not return video data.")


def generate_lyria_music(
    output_path: Path,
    mood: str = "playful",
    custom_prompt: Optional[str] = None,
    output_format: Literal["mp3", "wav"] = "mp3",
    client: Optional[genai.Client] = None,
) -> Path:
    """Blocked in $0 mode: Lyria is paid-only and must never be called."""
    del output_path, mood, custom_prompt, output_format, client
    require_free_quota("GEMINI_LYRIA", LYRIA_MODEL)
    raise ProviderExecutionBlocked("Lyria בתשלום בלבד וחסומה קבוע במסלול $0.")


def generate_channel_theme_song(
    output_path: Path,
    series_name_he: str = "עולם הקטנטנים",
    client: Optional[genai.Client] = None,
) -> Path:
    """Blocked in $0 mode because it delegates to paid-only Lyria."""
    prompt = (
        f"שיר פתיחה קצר, שמח, חמים וקליט לילדים בעברית לסדרת האנימציה '{series_name_he}'. "
        "כלי נגינה אקוסטיים רכים: יוקולילי, מרימבה, פסנתר חמים ופעמונים עדינים. "
        "קצב ידידותי ושמח (104 BPM), אווירה רגועה ומזמינה לילדים בגילאי 3 עד 6, "
        "פזמון קצר וקליט בעברית: 'בואו נצא למסע קטן, יחד בעולם הקטנטנים, חברים, צחוק וסיפורים חמים!'."
    )
    return generate_lyria_music(
        output_path=output_path,
        custom_prompt=prompt,
        output_format="mp3",
        client=client,
    )


def _upload_file_and_wait(genai_client: genai.Client, path: Path) -> tuple[str, str]:
    """Upload a local image via Gemini Files API and poll until ACTIVE."""
    uploaded = genai_client.files.upload(file=str(path))
    deadline = time.time() + 90
    while getattr(uploaded, "state", None) and str(uploaded.state).upper().endswith("PROCESSING"):
        if time.time() > deadline:
            raise TimeoutError(f"Timed out waiting for uploaded file {path.name}")
        time.sleep(2)
        uploaded = genai_client.files.get(name=uploaded.name)
    mime = getattr(uploaded, "mime_type", None) or ("image/png" if path.suffix.lower() == ".png" else "image/jpeg")
    return uploaded.uri, mime


def generate_omni_hero_clip(
    prompt: str,
    output_path: Path,
    first_frame_path: Optional[Path] = None,
    reference_image_paths: Optional[list[Path]] = None,
    duration_seconds: int = 5,
    resolution: Literal["720p", "1080p"] = "720p",
    aspect_ratio: Literal["16:9", "9:16"] = "16:9",
    client: Optional[genai.Client] = None,
) -> Path:
    """Blocked in $0 mode: Gemini Omni is paid-only and must never be called."""
    del prompt, output_path, first_frame_path, reference_image_paths
    del duration_seconds, resolution, aspect_ratio, client
    require_free_quota("GEMINI_OMNI", OMNI_VIDEO_MODEL)
    raise ProviderExecutionBlocked("Gemini Omni בתשלום בלבד וחסום קבוע במסלול $0.")


def get_ai_media_readiness() -> dict:
    """Return non-secret AI Studio media feature flags for the authenticated UI."""
    gemini_ready = bool(os.getenv("GEMINI_API_KEY", "").strip())
    quota_status = {
        "text": free_quota_status(
            "GEMINI_TEXT",
            os.getenv("GEMINI_TEXT_MODEL", "gemini-4-hydrogen").strip() or "gemini-4-hydrogen",
        ),
        "image": free_quota_status("POLLINATIONS_IMAGE", "pollinations-image"),
        "tts": free_quota_status(
            "GEMINI_TTS",
            os.getenv("GEMINI_TTS_MODEL", "gemini-3.8-flash-lite-tts").strip() or "gemini-3.8-flash-lite-tts",
        ),
        "lyria": free_quota_status("GEMINI_LYRIA", LYRIA_MODEL),
        "omni": free_quota_status("GEMINI_OMNI", OMNI_VIDEO_MODEL),
    }
    return {
        "gemini_ready": gemini_ready,
        "free_quota_ready": all(quota_status[key]["verified"] for key in ("text", "image", "tts")),
        "quota_status": quota_status,
        "lyria_enabled": False,
        "omni_hero_enabled": False,
        "paid_models_blocked": True,
        "studio_tts_enabled": os.getenv("GEMINI_TTS_QUALITY", "standard").strip().lower() == "studio",
        "invideo_project_url": os.getenv(
            "INVIDEO_PROJECT_URL",
            "https://invideo.io/@workspace-795584/1080p",
        ).strip(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Gemini AI Media Studio CLI (Lyria 3.5 & Omni 1.2 Flash)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_theme = sub.add_parser("theme-song", help="Generate original Hebrew channel theme song via Lyria 3.5")
    p_theme.add_argument("--series", default="עולם הקטנטנים")
    p_theme.add_argument("--output", default="assets/theme_song.mp3")

    p_music = sub.add_parser("music", help="Generate mood underscore via Lyria 3.5")
    p_music.add_argument("--mood", choices=list(MOOD_PROMPTS.keys()), default="playful")
    p_music.add_argument("--format", choices=["mp3", "wav"], default="mp3")
    p_music.add_argument("--output", required=True)

    p_hero = sub.add_parser("hero-clip", help="Generate animated Hero Shot via Gemini Omni 1.2 Flash")
    p_hero.add_argument("--prompt", required=True)
    p_hero.add_argument("--first-frame", type=Path, default=None)
    p_hero.add_argument("--duration", type=int, default=5)
    p_hero.add_argument("--resolution", choices=["720p", "1080p"], default="720p")
    p_hero.add_argument("--output", required=True)

    args = parser.parse_args(argv)
    if args.cmd == "theme-song":
        generate_channel_theme_song(Path(args.output), series_name_he=args.series)
    elif args.cmd == "music":
        generate_lyria_music(Path(args.output), mood=args.mood, output_format=args.format)
    elif args.cmd == "hero-clip":
        generate_omni_hero_clip(
            prompt=args.prompt,
            output_path=Path(args.output),
            first_frame_path=args.first_frame,
            duration_seconds=args.duration,
            resolution=args.resolution,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
