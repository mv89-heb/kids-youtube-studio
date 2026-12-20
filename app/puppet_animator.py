"""2.5D Layered Puppet Animation Engine for עולם הקטנטנים ($0 CPU-only).

Turns a 16:9 storybook background + Hebrew Gemini TTS WAV audio into a lively
720p/24fps animated episode featuring:
- Original 'החבר הקטן' shaded layered puppet (sky-blue rounded woodland creature,
  leaf-shaped ears, warm amber eyes with specular highlights, cheek freckles,
  cream belly, knitted coral-orange scarf with ivory dots).
- Real-time Hebrew lip-sync driven by the exact per-frame WAV RMS loudness envelope.
- Natural eye blinking, gentle breathing bob, ear/body bounce, and scene moods
  (happy, curious, surprised, calm_sleepy).
- Smooth background Pan/Zoom + drifting golden fireflies/sparkles overlay.
- Native Hebrew RTL timed story subtitles rendered via FFmpeg libass (.ass).
"""

from __future__ import annotations

import logging
import math
import subprocess
import tempfile
import wave
import struct
from pathlib import Path
from typing import Literal, Optional

from PIL import Image, ImageDraw, ImageFilter

logger = logging.getLogger(__name__)

VIDEO_WIDTH = 1280
VIDEO_HEIGHT = 720
VIDEO_FPS = 24
MoodType = Literal["happy", "curious", "surprised", "sleepy"]


def infer_scene_mood(narration_he: str, image_prompt_en: str = "") -> MoodType:
    """Infer gentle character expression from Hebrew narration and English prompt."""
    text = f"{narration_he} {image_prompt_en}".lower()
    sleepy_words = ("לילה טוב", "שינה", "חלומות", "להירדם", "לנום", "sleep", "bedtime", "dream")
    surprised_words = ("וואו", "הפתעה", "פתאום", "רעם", "גשם", "נפל", "כעס", "surprise", "thunder", "wonder")
    curious_words = ("למה", "איך", "גילה", "מגלה", "חיפש", "מסע", "שאל", "?", "curious", "discover", "explore")

    if any(w in text for w in sleepy_words):
        return "sleepy"
    if any(w in text for w in surprised_words):
        return "surprised"
    if any(w in text for w in curious_words):
        return "curious"
    return "happy"


def extract_mouth_envelope(wav_path: Path, fps: int = VIDEO_FPS, total_frames: Optional[int] = None) -> list[int]:
    """Compute per-frame mouth openness level (0=closed, 1=small, 2=medium, 3=wide) from a WAV file."""
    rms_values: list[float] = []
    try:
        with wave.open(str(wav_path), "rb") as wf:
            channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            framerate = wf.getframerate()
            nframes = wf.getnframes()
            raw = wf.readframes(nframes)
    except Exception as exc:
        logger.warning("Could not read WAV envelope from %s (%s); using gentle synthetic rhythm", wav_path.name, exc)
        count = total_frames or (fps * 4)
        return [1 if (i % 6) in (1, 2, 3) else 0 for i in range(count)]

    if sampwidth != 2 or not raw:
        count = total_frames or max(1, int((nframes / max(1, framerate)) * fps))
        return [1 if (i % 6) in (1, 2, 3) else 0 for i in range(count)]

    sample_count = len(raw) // 2
    samples = struct.unpack(f"<{sample_count}h", raw)
    if channels > 1:
        samples = samples[::channels]

    samples_per_frame = max(1, int(round(framerate / fps)))
    frame_count = total_frames if total_frames is not None else max(1, int(math.ceil(len(samples) / samples_per_frame)))

    for f_idx in range(frame_count):
        start = f_idx * samples_per_frame
        end = min(len(samples), start + samples_per_frame)
        if start >= len(samples) or end <= start:
            rms_values.append(0.0)
            continue
        chunk = samples[start:end]
        # Sample every 4th value for speed while remaining accurate at 24kHz+
        step = max(1, len(chunk) // 120)
        sub = chunk[::step]
        mean_sq = sum(s * s for s in sub) / max(1, len(sub))
        rms_values.append(math.sqrt(mean_sq))

    peak = max(rms_values) if rms_values else 0.0
    if peak < 1e-3:
        return [0] * frame_count

    # Smooth over 3 frames and quantize into 4 viseme levels
    levels: list[int] = []
    for i in range(frame_count):
        lo = max(0, i - 1)
        hi = min(frame_count, i + 2)
        smoothed = sum(rms_values[lo:hi]) / (hi - lo)
        norm = smoothed / peak
        if norm < 0.08:
            levels.append(0)
        elif norm < 0.28:
            levels.append(1)
        elif norm < 0.56:
            levels.append(2)
        else:
            levels.append(3)
    return levels


def _draw_shaded_ellipse(
    img: Image.Image,
    bbox: tuple[int, int, int, int],
    base_rgb: tuple[int, int, int],
    highlight_rgb: tuple[int, int, int],
    shadow_rgb: tuple[int, int, int],
    outline_rgb: Optional[tuple[int, int, int]] = None,
    outline_width: int = 4,
) -> None:
    """Draw a solid, soft 3D-shaded rounded ellipse onto an RGBA canvas."""
    x0, y0, x1, y1 = bbox
    w, h = max(1, x1 - x0), max(1, y1 - y0)

    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).ellipse(bbox, fill=255)

    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).ellipse(bbox, fill=(*base_rgb, 255))

    # Inner soft bottom-right shadow (composited over solid base, keeping alpha=255 inside mask)
    shadow_layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow_layer).ellipse(
        (x0 + int(w * 0.10), y0 + int(h * 0.16), x1 + int(w * 0.08), y1 + int(h * 0.10)),
        fill=(*shadow_rgb, 120),
    )
    shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(radius=max(6, w // 14)))
    with_shadow = Image.alpha_composite(layer, shadow_layer)
    layer = Image.composite(with_shadow, layer, mask)

    # Soft upper-left highlight
    hi_layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(hi_layer).ellipse(
        (x0 + int(w * 0.10), y0 + int(h * 0.05), x0 + int(w * 0.64), y0 + int(h * 0.48)),
        fill=(*highlight_rgb, 130),
    )
    hi_layer = hi_layer.filter(ImageFilter.GaussianBlur(radius=max(6, w // 12)))
    with_hi = Image.alpha_composite(layer, hi_layer)
    layer = Image.composite(with_hi, layer, mask)

    if outline_rgb:
        ImageDraw.Draw(layer).ellipse(bbox, outline=(*outline_rgb, 215), width=outline_width)

    img.alpha_composite(layer)


def render_puppet_sprite(
    mood: MoodType = "happy",
    mouth_level: int = 0,
    blink_state: int = 0,
    ear_tilt: float = 0.0,
    target_height: int = 390,
) -> Image.Image:
    """Render supersampled 2.5D shaded sprite of 'החבר הקטן' with RGBA transparency.

    blink_state: 0=open, 1=half-closed, 2=closed
    mouth_level: 0=closed smile, 1=small open, 2=medium open, 3=wide expressive open
    """
    # Render at 2x resolution for crisp antialiasing, then downsample
    W, H = 640, 760
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))

    sky_base = (146, 198, 232)
    sky_hi = (205, 234, 252)
    sky_sh = (96, 148, 186)
    outline = (78, 118, 150)
    cream_base = (247, 239, 218)
    cream_hi = (255, 252, 242)
    cream_sh = (218, 204, 174)
    coral_base = (224, 116, 84)
    coral_hi = (245, 154, 124)
    coral_sh = (172, 76, 52)
    ivory = (252, 246, 232)

    # 1. Soft rounded leaf-shaped ears (slightly swaying with ear_tilt)
    ear_dx = int(round(ear_tilt * 10))
    left_ear = Image.new("RGBA", (140, 200), (0, 0, 0, 0))
    _draw_shaded_ellipse(left_ear, (22, 12, 118, 186), sky_base, sky_hi, sky_sh, outline, 4)
    ImageDraw.Draw(left_ear).ellipse((48, 48, 92, 152), fill=(*sky_sh, 105))
    left_ear_rot = left_ear.rotate(22 - ear_dx * 0.6, resample=Image.Resampling.BICUBIC, expand=True)
    canvas.alpha_composite(left_ear_rot, (124 + ear_dx, 56))

    right_ear = Image.new("RGBA", (140, 200), (0, 0, 0, 0))
    _draw_shaded_ellipse(right_ear, (22, 12, 118, 186), sky_base, sky_hi, sky_sh, outline, 4)
    ImageDraw.Draw(right_ear).ellipse((48, 48, 92, 152), fill=(*sky_sh, 105))
    right_ear_rot = right_ear.rotate(-22 - ear_dx * 0.6, resample=Image.Resampling.BICUBIC, expand=True)
    canvas.alpha_composite(right_ear_rot, (W - 124 - right_ear_rot.width + ear_dx, 56))

    # 2. Cute little feet
    _draw_shaded_ellipse(canvas, (220, 650, 305, 712), sky_base, sky_hi, sky_sh, outline, 3)
    _draw_shaded_ellipse(canvas, (335, 650, 420, 712), sky_base, sky_hi, sky_sh, outline, 3)

    # 3. Arms (slightly lifted when happy/surprised)
    arm_lift = -18 if mood in ("happy", "surprised") and mouth_level >= 2 else 0
    _draw_shaded_ellipse(canvas, (132, 462 + arm_lift, 224, 590 + arm_lift), sky_base, sky_hi, sky_sh, outline, 3)
    _draw_shaded_ellipse(canvas, (416, 462 + arm_lift, 508, 590 + arm_lift), sky_base, sky_hi, sky_sh, outline, 3)

    # 4. Plump rounded torso
    _draw_shaded_ellipse(canvas, (176, 410, 464, 686), sky_base, sky_hi, sky_sh, outline, 4)

    # 5. Soft cream belly
    _draw_shaded_ellipse(canvas, (226, 468, 414, 656), cream_base, cream_hi, cream_sh, None, 0)

    # 6. Round friendly head
    _draw_shaded_ellipse(canvas, (164, 174, 476, 456), sky_base, sky_hi, sky_sh, outline, 4)

    # Little tuft of fur on top of head
    tuft = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    td = ImageDraw.Draw(tuft)
    td.polygon([(304, 180), (318, 146), (332, 178)], fill=(*sky_base, 255))
    td.polygon([(322, 178), (340, 152), (348, 182)], fill=(*sky_hi, 230))
    canvas.alpha_composite(tuft)

    # 7. Knitted coral-orange scarf + hanging tail with 3 ivory dots
    scarf = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(scarf)
    # Scarf neck wrap
    sd.rounded_rectangle((182, 414, 458, 478), radius=30, fill=(*coral_base, 255), outline=(*coral_sh, 220), width=4)
    # Subtle knit rib lines
    for rx in range(208, 444, 24):
        sd.line([(rx, 420), (rx - 6, 472)], fill=(*coral_sh, 95), width=3)
    # Hanging scarf tail
    sd.rounded_rectangle((344, 444, 414, 610), radius=16, fill=(*coral_base, 255), outline=(*coral_sh, 220), width=4)
    # Fringe tassels
    for fx in range(352, 410, 11):
        sd.line([(fx, 610), (fx, 634)], fill=(*coral_sh, 230), width=4)
    # Exactly 3 ivory dots on the hanging scarf
    for dx, dy in ((378, 482), (366, 528), (390, 570)):
        sd.ellipse((dx - 10, dy - 10, dx + 10, dy + 10), fill=(*ivory, 255))
    canvas.alpha_composite(scarf)

    # 8. Face features: rosy cheeks + 3 tiny freckles each side
    face = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    fd = ImageDraw.Draw(face)
    blush = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    bd = ImageDraw.Draw(blush)
    bd.ellipse((194, 336, 254, 376), fill=(238, 146, 134, 95))
    bd.ellipse((386, 336, 446, 376), fill=(238, 146, 134, 95))
    blush = blush.filter(ImageFilter.GaussianBlur(radius=9))
    canvas.alpha_composite(blush)

    freckle_color = (166, 112, 86, 210)
    for fx, fy in ((208, 344), (222, 354), (235, 346), (405, 346), (418, 354), (432, 344)):
        fd.ellipse((fx - 4, fy - 4, fx + 4, fy + 4), fill=freckle_color)

    # Cute soft nose
    fd.ellipse((306, 336, 334, 354), fill=(76, 112, 138, 255))
    fd.ellipse((312, 339, 322, 345), fill=(180, 214, 236, 180))

    # Eyebrows according to mood
    brow_col = (72, 110, 140, 235)
    if mood == "curious":
        fd.arc((226, 250, 276, 282), 195, 345, fill=brow_col, width=6)
        fd.arc((364, 240, 414, 272), 195, 345, fill=brow_col, width=6)
    elif mood == "surprised":
        fd.arc((226, 236, 276, 268), 195, 345, fill=brow_col, width=6)
        fd.arc((364, 236, 414, 268), 195, 345, fill=brow_col, width=6)
    elif mood == "sleepy":
        fd.line([(230, 268), (274, 262)], fill=brow_col, width=6)
        fd.line([(366, 262), (410, 268)], fill=brow_col, width=6)
    else:
        fd.arc((228, 252, 276, 282), 200, 340, fill=brow_col, width=6)
        fd.arc((364, 252, 412, 282), 200, 340, fill=brow_col, width=6)

    # Eyes (amber irises + warm catchlights + smooth blink)
    effective_blink = 2 if (blink_state == 2) else (1 if (blink_state == 1 or mood == "sleepy") else 0)
    for cx in (254, 386):
        cy = 310
        if effective_blink == 2:
            fd.arc((cx - 26, cy - 8, cx + 26, cy + 20), 10, 170, fill=(56, 74, 92, 255), width=7)
        else:
            # Outer dark rim
            fd.ellipse((cx - 26, cy - 28, cx + 26, cy + 26), fill=(52, 34, 20, 255))
            # Warm amber iris
            fd.ellipse((cx - 22, cy - 22, cx + 22, cy + 22), fill=(184, 112, 42, 255))
            # Pupil
            fd.ellipse((cx - 14, cy - 15, cx + 14, cy + 14), fill=(32, 20, 12, 255))
            # Glossy catchlights
            fd.ellipse((cx - 12, cy - 16, cx - 1, cy - 5), fill=(255, 255, 255, 245))
            fd.ellipse((cx + 6, cy + 4, cx + 12, cy + 10), fill=(255, 255, 255, 190))
            if effective_blink == 1:
                # Soft sleepy / half-blink upper lid
                fd.pieslice((cx - 28, cy - 30, cx + 28, cy + 18), 180, 360, fill=(*sky_base, 255))
                fd.line([(cx - 26, cy - 6), (cx + 26, cy - 6)], fill=(56, 74, 92, 255), width=5)

    # Lip-synced Mouth (4 viseme states)
    mouth_outline = (64, 92, 114, 255)
    mouth_inside = (168, 72, 76, 255)
    tongue_col = (232, 132, 134, 255)
    if mouth_level <= 0:
        # Gentle closed smile
        fd.arc((286, 348, 354, 386), 18, 162, fill=mouth_outline, width=6)
    elif mouth_level == 1:
        # Small gentle speaking mouth
        fd.ellipse((302, 362, 338, 386), fill=mouth_inside, outline=mouth_outline, width=5)
    elif mouth_level == 2:
        # Medium open cheerful mouth with hint of tongue
        fd.chord((292, 356, 348, 398), 0, 180, fill=mouth_inside, outline=mouth_outline, width=5)
        fd.ellipse((306, 380, 334, 395), fill=tongue_col)
        fd.line([(292, 377), (348, 377)], fill=mouth_outline, width=4)
    else:
        # Wide expressive speaking mouth
        fd.ellipse((288, 358, 352, 408), fill=mouth_inside, outline=mouth_outline, width=5)
        fd.ellipse((302, 386, 338, 405), fill=tongue_col)

    canvas.alpha_composite(face)

    # Downsample smoothly to target_height
    aspect = W / H
    target_w = max(1, int(round(target_height * aspect)))
    return canvas.resize((target_w, target_height), Image.Resampling.LANCZOS)


def _format_ass_time(seconds: float) -> str:
    """Format seconds as ASS timestamp H:MM:SS.cc."""
    s = max(0.0, seconds)
    hours = int(s // 3600)
    minutes = int((s % 3600) // 60)
    secs = s % 60
    return f"{hours}:{minutes:02d}:{secs:05.2f}"


def _split_hebrew_subtitle_chunks(text_he: str, max_words_per_chunk: int = 7) -> list[str]:
    """Split Hebrew narration into 2-4 crisp, readable subtitle chunks."""
    words = [w for w in (text_he or "").strip().split() if w]
    if not words:
        return []
    chunks: list[str] = []
    for i in range(0, len(words), max_words_per_chunk):
        chunks.append(" ".join(words[i : i + max_words_per_chunk]))
    # Balance tiny orphan trailing chunk
    if len(chunks) >= 2 and len(chunks[-1].split()) <= 2:
        chunks[-2] = f"{chunks[-2]} {chunks[-1]}"
        chunks.pop()
    return chunks


def write_scene_ass_subtitles(text_he: str, audio_duration: float, ass_path: Path) -> Path:
    """Write a styled Hebrew RTL .ass subtitle file timed smoothly across the narration."""
    chunks = _split_hebrew_subtitle_chunks(text_he)
    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {VIDEO_WIDTH}\n"
        f"PlayResY: {VIDEO_HEIGHT}\n"
        "WrapStyle: 0\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        # Warm cream text, soft dark pill backdrop (BorderStyle=3), Noto Sans Hebrew
        "Style: StoryHe,Noto Sans Hebrew,40,&H00F8FAFC,&H000000FF,&H80141B29,&HA0141B29,"
        "1,0,0,0,100,100,0,0,3,12,0,2,60,60,34,177\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    events: list[str] = []
    if chunks and audio_duration > 0:
        total_chars = max(1, sum(len(c) for c in chunks))
        cursor = 0.05
        usable = max(0.4, audio_duration - 0.1)
        for idx, chunk in enumerate(chunks):
            share = usable * (len(chunk) / total_chars)
            end = min(audio_duration, cursor + share) if idx < len(chunks) - 1 else audio_duration
            safe_text = chunk.replace("\n", " ").replace("{", "").replace("}", "")
            # Add Right-to-Left Mark (\u200f) so punctuation stays cleanly on the left in Hebrew
            rtl_text = f"\u200f{safe_text}\u200f"
            events.append(
                f"Dialogue: 0,{_format_ass_time(cursor)},{_format_ass_time(end)},StoryHe,,0,0,0,,{{\\fad(180,180)}}{rtl_text}"
            )
            cursor = end

    ass_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
    return ass_path


def _escape_ffmpeg_filter_path(path: Path) -> str:
    """Escape a filesystem path for FFmpeg's ass= filter on Windows and Linux."""
    posix = path.resolve().as_posix()
    return posix.replace(":", "\\:").replace("'", "\\'")


def create_puppet_scene_clip(
    background_image_path: Path,
    audio_path: Path,
    audio_duration: float,
    narration_he: str,
    image_prompt_en: str,
    output_path: Path,
    scene_number: int,
    ffmpeg_bin: str,
    padding_seconds: float = 0.45,
    cinematic_motion: bool = True,
) -> Path:
    """Render a 720p/24fps 2.5D animated puppet clip with lip-sync, sparkles, and Hebrew subtitles."""
    clip_duration = audio_duration + padding_seconds
    total_frames = max(1, int(round(clip_duration * VIDEO_FPS)))
    mood = infer_scene_mood(narration_he, image_prompt_en)
    mouth_levels = extract_mouth_envelope(audio_path, fps=VIDEO_FPS, total_frames=total_frames)

    # Prepare scaled background for subtle pan/zoom (1440x810 gives smooth motion at low RAM)
    bg_w, bg_h = 1440, 810
    with Image.open(background_image_path) as raw_bg:
        bg_img = raw_bg.convert("RGB").resize((bg_w, bg_h), Image.Resampling.LANCZOS)

    # Pre-render and cache puppet sprites for this scene's mood (~12 small RGBA images max)
    sprite_cache: dict[tuple[int, int], Image.Image] = {}
    puppet_h = 375
    for b_state in (0, 1, 2):
        for m_lvl in (0, 1, 2, 3):
            sprite_cache[(b_state, m_lvl)] = render_puppet_sprite(
                mood=mood,
                mouth_level=m_lvl,
                blink_state=b_state,
                ear_tilt=0.35 if m_lvl >= 2 else 0.0,
                target_height=puppet_h,
            )

    sample_sprite = sprite_cache[(0, 0)]
    pw, ph = sample_sprite.size

    # Soft ground contact shadow
    shadow_img = Image.new("RGBA", (pw, 64), (0, 0, 0, 0))
    ImageDraw.Draw(shadow_img).ellipse((int(pw * 0.16), 14, int(pw * 0.84), 50), fill=(18, 28, 44, 105))
    shadow_img = shadow_img.filter(ImageFilter.GaussianBlur(radius=10))

    # Deterministic floating golden sparkles/fireflies for this scene
    sparkles = [
        (
            ((scene_number * 97 + k * 149) % (VIDEO_WIDTH - 80)) + 40,
            ((scene_number * 53 + k * 89) % (VIDEO_HEIGHT - 220)) + 40,
            3 + (k % 3),
            0.7 + (k % 5) * 0.25,
            k * 0.9,
        )
        for k in range(10)
    ]

    # Alternate character placement gently (left / right / center-right)
    anchor_x = int(VIDEO_WIDTH * (0.26 if scene_number % 2 == 1 else 0.72)) - pw // 2
    anchor_y = VIDEO_HEIGHT - ph - 88  # Leaves clean breathing room above bottom subtitles

    # Write timed Hebrew RTL .ass subtitles
    ass_path = output_path.with_suffix(".ass")
    write_scene_ass_subtitles(narration_he, audio_duration, ass_path)

    fade_dur = min(0.25, clip_duration / 4.0)
    fade_out_start = max(0.0, clip_duration - fade_dur)
    escaped_ass = _escape_ffmpeg_filter_path(ass_path)
    vf = (f"ass='{escaped_ass}',format=yuv420p" if cinematic_motion else (
        f"ass='{escaped_ass}',"
        f"fade=t=in:st=0:d={fade_dur:.3f},"
        f"fade=t=out:st={fade_out_start:.3f}:d={fade_dur:.3f},"
        "format=yuv420p"
    ))
    af = f"apad=pad_dur={padding_seconds:.2f}"

    cmd = [
        ffmpeg_bin,
        "-y",
        "-loglevel",
        "error",
        "-threads",
        "2",
        "-f",
        "rawvideo",
        "-vcodec",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{VIDEO_WIDTH}x{VIDEO_HEIGHT}",
        "-r",
        str(VIDEO_FPS),
        "-i",
        "pipe:0",
        "-i",
        str(audio_path),
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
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

    max_dx = bg_w - VIDEO_WIDTH
    max_dy = bg_h - VIDEO_HEIGHT
    pan_dir = 1 if scene_number % 2 == 1 else -1

    with tempfile.TemporaryFile(mode="w+b") as stderr_file:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=stderr_file)
        assert proc.stdin is not None
        try:
            for f_idx in range(total_frames):
                t = f_idx / VIDEO_FPS
                prog = f_idx / max(1, total_frames - 1)

                # 1. Smoothly pan background
                if pan_dir > 0:
                    crop_x = int(prog * max_dx)
                else:
                    crop_x = int((1.0 - prog) * max_dx)
                crop_y = int(max_dy * 0.5 + math.sin(prog * math.pi) * (max_dy * 0.25))
                crop_x = max(0, min(max_dx, crop_x))
                crop_y = max(0, min(max_dy, crop_y))

                frame = bg_img.crop((crop_x, crop_y, crop_x + VIDEO_WIDTH, crop_y + VIDEO_HEIGHT)).convert("RGBA")

                # 2. Gentle floating golden fireflies/sparkles (drawn directly in RGBA mode — low RAM)
                sdraw = ImageDraw.Draw(frame, "RGBA")
                for sx, sy, rad, spd, phase in sparkles:
                    px = int((sx + math.sin(t * spd + phase) * 28) % VIDEO_WIDTH)
                    py = int((sy - t * (12 * spd) + math.cos(t * spd + phase) * 14) % (VIDEO_HEIGHT - 160))
                    alpha = int(75 + 115 * (0.5 + 0.5 * math.sin(t * 2.6 * spd + phase)))
                    sdraw.ellipse((px - rad - 3, py - rad - 3, px + rad + 3, py + rad + 3), fill=(255, 232, 156, alpha // 3))
                    sdraw.ellipse((px - rad, py - rad, px + rad, py + rad), fill=(255, 246, 200, alpha))

                # 3. Eye blink cycle (~every 3.4s) + lip-sync mouth level + gentle bounce
                blink_cycle = f_idx % 82
                if blink_cycle in (74, 77):
                    blink_state = 1
                elif blink_cycle in (75, 76):
                    blink_state = 2
                else:
                    blink_state = 0

                mouth_lvl = mouth_levels[f_idx] if f_idx < len(mouth_levels) else 0
                talk_boost = 4.0 if mouth_lvl >= 2 else 0.0
                bob_y = int(round(math.sin(t * 2.6) * 6.0 - talk_boost))
                sway_x = int(round(math.sin(t * 1.3) * 5.0))
                intro_slide = int(round((1.0 - min(1.0, t / 0.5)) * 28))

                char_x = anchor_x + sway_x
                char_y = anchor_y + bob_y + intro_slide

                frame.alpha_composite(shadow_img, (char_x, anchor_y + ph - 42))
                frame.alpha_composite(sprite_cache[(blink_state, mouth_lvl)], (char_x, char_y))

                proc.stdin.write(frame.convert("RGB").tobytes())

            proc.stdin.close()
            ret = proc.wait()
            stderr_file.seek(0)
            stderr_out = stderr_file.read().decode("utf-8", errors="replace")
            if ret != 0:
                raise RuntimeError(f"שגיאת FFmpeg ברינדור דמות מונפשת לסצנה {scene_number}: {stderr_out[-600:]}")
        finally:
            if proc.stdin and not proc.stdin.closed:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
            ass_path.unlink(missing_ok=True)

    return output_path
