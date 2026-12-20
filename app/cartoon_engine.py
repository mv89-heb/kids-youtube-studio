"""Articulated 2D TV Cartoon Animation Engine for עולם הקטנטנים ($0 CPU-only).

Renders broadcast-style 720p/24fps 2D cel-shaded episodes inspired by modern
preschool television animation (using 100% original characters and art):
- 4 articulated original 2D cel-shaded cast members (hero, mom, dad, friend)
  with crisp colored outlines, 2-tone cel shading, and distinct silhouettes.
- Per-frame articulated limbs (arms, feet, head tilt, ear follow-through,
  squash-and-stretch) driven by beat actions (walk_in, wave, jump, nod, point,
  hug_lean, look_around).
- Active speaker / reactive listener staging with automatic eye-gaze tracking
  so characters look at each other during dialogue.
- 5-viseme Hebrew lip-sync extracted from WAV RMS loudness + spectral energy.
- TV-style camera cuts per dialogue beat (wide, two_shot, closeup, reaction)
  with subtle background parallax and time-of-day living atmosphere.
- Crisp Hebrew RTL timed subtitles via FFmpeg libass (.ass).
"""

from __future__ import annotations

import logging
import math
import os
import struct
import subprocess
import tempfile
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Optional, Sequence

from PIL import Image, ImageDraw, ImageFilter

from app.animation_timing import Camera, action_envelope, blend_camera, blink_level, smoothstep
from app.puppet_animator import (
    VIDEO_FPS,
    VIDEO_HEIGHT,
    VIDEO_WIDTH,
    _escape_ffmpeg_filter_path,
    _format_ass_time,
    _split_hebrew_subtitle_chunks,
)
from app.sound_design import synthesize_theme_jingle

logger = logging.getLogger(__name__)

SpeakerId = Literal["hero", "mom", "dad", "friend", "grandma", "guide", "narrator"]
EmotionType = Literal["happy", "curious", "excited", "surprised", "sad", "calm", "sleepy", "laughing"]
ActionType = Literal["idle", "walk_in", "wave", "jump", "nod", "point", "hug_lean", "look_around"]
CameraShotType = Literal["wide", "two_shot", "closeup", "reaction"]
SettingTimeType = Literal["morning", "day", "sunset", "night"]
ScenePropType = Literal["none", "butterfly", "bubbles", "rain", "stars_moon", "ball", "flowers"]


@dataclass(frozen=True)
class CharacterPalette:
    key: str
    name_he: str
    body: tuple[int, int, int]
    body_shadow: tuple[int, int, int]
    body_highlight: tuple[int, int, int]
    outline: tuple[int, int, int]
    belly: tuple[int, int, int]
    belly_shadow: tuple[int, int, int]
    iris: tuple[int, int, int]
    accessory: tuple[int, int, int]
    accessory_shadow: tuple[int, int, int]
    accessory_detail: tuple[int, int, int]
    cheek: tuple[int, int, int]
    height_scale: float
    accessory_kind: Literal["scarf", "collar", "vest", "bandana", "shawl", "badge"]
    has_freckles: bool = False
    has_lashes: bool = False
    thick_brows: bool = False
    has_glasses: bool = False
    subtitle_color_ass: str = "&H00F8FAFC"


CHARACTER_PALETTES: dict[str, CharacterPalette] = {
    "hero": CharacterPalette(
        key="hero",
        name_he="החבר הקטן",
        body=(132, 198, 240),
        body_shadow=(98, 162, 208),
        body_highlight=(186, 228, 252),
        outline=(54, 96, 130),
        belly=(252, 245, 224),
        belly_shadow=(230, 218, 190),
        iris=(196, 122, 44),
        accessory=(238, 114, 82),
        accessory_shadow=(186, 76, 50),
        accessory_detail=(255, 248, 234),
        cheek=(244, 148, 138),
        height_scale=0.86,
        accessory_kind="scarf",
        has_freckles=True,
        subtitle_color_ass="&H00FFF8E7",
    ),
    "mom": CharacterPalette(
        key="mom",
        name_he="אמא",
        body=(184, 158, 228),
        body_shadow=(148, 120, 196),
        body_highlight=(218, 200, 248),
        outline=(86, 62, 128),
        belly=(255, 242, 228),
        belly_shadow=(234, 214, 194),
        iris=(112, 148, 92),
        accessory=(120, 186, 142),
        accessory_shadow=(82, 140, 102),
        accessory_detail=(255, 232, 128),
        cheek=(242, 154, 162),
        height_scale=1.08,
        accessory_kind="collar",
        has_lashes=True,
        subtitle_color_ass="&H00FDE7FF",
    ),
    "dad": CharacterPalette(
        key="dad",
        name_he="אבא",
        body=(238, 178, 110),
        body_shadow=(204, 142, 76),
        body_highlight=(252, 210, 156),
        outline=(128, 78, 36),
        belly=(254, 246, 228),
        belly_shadow=(230, 216, 188),
        iris=(118, 78, 42),
        accessory=(62, 126, 146),
        accessory_shadow=(40, 92, 108),
        accessory_detail=(246, 206, 98),
        cheek=(236, 138, 112),
        height_scale=1.14,
        accessory_kind="vest",
        thick_brows=True,
        subtitle_color_ass="&H00E0F7FF",
    ),
    "friend": CharacterPalette(
        key="friend",
        name_he="נועה",
        body=(132, 214, 184),
        body_shadow=(94, 178, 148),
        body_highlight=(182, 238, 216),
        outline=(50, 114, 92),
        belly=(252, 249, 232),
        belly_shadow=(226, 220, 196),
        iris=(148, 102, 58),
        accessory=(246, 206, 86),
        accessory_shadow=(204, 160, 48),
        accessory_detail=(255, 255, 255),
        cheek=(246, 152, 148),
        height_scale=0.84,
        accessory_kind="bandana",
        has_lashes=True,
        subtitle_color_ass="&H00E4FFEC",
    ),
    "grandma": CharacterPalette(
        key="grandma",
        name_he="סבתא",
        body=(222, 174, 200),
        body_shadow=(186, 136, 166),
        body_highlight=(244, 212, 230),
        outline=(118, 70, 98),
        belly=(255, 246, 236),
        belly_shadow=(234, 218, 204),
        iris=(126, 106, 148),
        accessory=(142, 184, 158),
        accessory_shadow=(96, 138, 112),
        accessory_detail=(252, 224, 132),
        cheek=(246, 156, 168),
        height_scale=1.02,
        accessory_kind="shawl",
        has_lashes=True,
        has_glasses=True,
        subtitle_color_ass="&H00FFEAF6",
    ),
    "guide": CharacterPalette(
        key="guide",
        name_he="הגננת",
        body=(124, 196, 200),
        body_shadow=(88, 158, 164),
        body_highlight=(176, 230, 234),
        outline=(48, 104, 110),
        belly=(252, 252, 246),
        belly_shadow=(224, 230, 226),
        iris=(96, 128, 78),
        accessory=(250, 248, 240),
        accessory_shadow=(188, 196, 196),
        accessory_detail=(242, 146, 102),
        cheek=(242, 158, 152),
        height_scale=1.08,
        accessory_kind="badge",
        has_lashes=True,
        subtitle_color_ass="&H00E2FFFF",
    ),
}


@dataclass
class TimedBeat:
    speaker: SpeakerId
    text_he: str
    emotion: EmotionType
    action: ActionType
    camera_shot: CameraShotType
    start_sec: float
    end_sec: float


def extract_viseme_envelope(
    wav_path: Path,
    fps: int = VIDEO_FPS,
    total_frames: Optional[int] = None,
) -> list[int]:
    """Extract 5-level lip-sync viseme envelope (0=closed..4=wide open) from a WAV file.

    Uses per-frame RMS energy combined with zero-crossing brightness so vowels and
    open syllables feel natural and expressive in Hebrew speech.
    """
    rms_values: list[float] = []
    zcr_values: list[float] = []
    try:
        with wave.open(str(wav_path), "rb") as wf:
            channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            framerate = wf.getframerate()
            nframes = wf.getnframes()
            raw = wf.readframes(nframes)
    except Exception as exc:
        logger.warning("Could not read WAV %s (%s); using gentle synthetic visemes", wav_path.name, exc)
        count = total_frames or (fps * 4)
        return [2 if (i % 6) in (1, 2, 3) else 0 for i in range(count)]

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
            zcr_values.append(0.0)
            continue
        chunk = samples[start:end]
        step = max(1, len(chunk) // 140)
        sub = chunk[::step]
        mean_sq = sum(s * s for s in sub) / max(1, len(sub))
        rms_values.append(math.sqrt(mean_sq))
        crossings = sum(1 for a, b in zip(sub, sub[1:]) if (a >= 0) != (b >= 0))
        zcr_values.append(crossings / max(1, len(sub) - 1))

    peak = max(rms_values) if rms_values else 0.0
    if peak < 1e-3:
        return [0] * frame_count

    visemes: list[int] = []
    for i in range(frame_count):
        lo = max(0, i - 1)
        hi = min(frame_count, i + 2)
        smoothed = sum(rms_values[lo:hi]) / (hi - lo)
        norm = smoothed / peak
        if norm < 0.07:
            visemes.append(0)
        elif norm < 0.24:
            # Distinguish narrow 'O/U' (1) vs gentle 'E/I' (2) via zero-crossing brightness
            visemes.append(1 if zcr_values[i] < 0.16 else 2)
        elif norm < 0.52:
            visemes.append(2)
        elif norm < 0.78:
            visemes.append(3)
        else:
            visemes.append(4)
    return visemes


def _cel_ellipse(
    canvas: Image.Image,
    bbox: tuple[int, int, int, int],
    base_rgb: tuple[int, int, int],
    shadow_rgb: tuple[int, int, int],
    highlight_rgb: tuple[int, int, int],
    outline_rgb: Optional[tuple[int, int, int]],
    outline_width: int = 6,
) -> None:
    """Draw a crisp 2D TV cel-shaded ellipse with clean crescent shadow & colored outline."""
    x0, y0, x1, y1 = bbox
    w, h = max(1, x1 - x0), max(1, y1 - y0)

    mask = Image.new("L", canvas.size, 0)
    ImageDraw.Draw(mask).ellipse(bbox, fill=255)

    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    draw.ellipse(bbox, fill=(*base_rgb, 255))

    # Crisp 2-tone cel crescent shadow on bottom-right
    sh_layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    sh_draw = ImageDraw.Draw(sh_layer)
    sh_draw.ellipse(bbox, fill=(*shadow_rgb, 145))
    # Carve out lit upper-left area
    sh_draw.ellipse(
        (x0 - int(w * 0.10), y0 - int(h * 0.14), x1 - int(w * 0.10), y1 - int(h * 0.12)),
        fill=(0, 0, 0, 0),
    )
    with_sh = Image.alpha_composite(layer, sh_layer)
    layer = Image.composite(with_sh, layer, mask)

    # Clean cel top-left rim highlight
    hi_layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    ImageDraw.Draw(hi_layer).ellipse(
        (x0 + int(w * 0.14), y0 + int(h * 0.08), x0 + int(w * 0.54), y0 + int(h * 0.30)),
        fill=(*highlight_rgb, 140),
    )
    with_hi = Image.alpha_composite(layer, hi_layer)
    layer = Image.composite(with_hi, layer, mask)

    if outline_rgb and outline_width > 0:
        ImageDraw.Draw(layer).ellipse(bbox, outline=(*outline_rgb, 255), width=outline_width)

    canvas.alpha_composite(layer)


class ArticulatedCharacterRig:
    """Pre-rendered modular 2D cel-shaded rig for a single cast member."""

    def __init__(self, palette: CharacterPalette, base_height: int = 380) -> None:
        self.palette = palette
        self.target_h = int(round(base_height * palette.height_scale))
        self.scale = self.target_h / 760.0
        # Pre-render static modular limbs & torso at 2x supersampling then downsample
        self.torso_img = self._build_torso()
        self.arm_left_img = self._build_arm(is_left=True)
        self.arm_right_img = self._build_arm(is_left=False)
        self.foot_img = self._build_foot()
        self.tail_img = self._build_tail()
        self.ear_left_img = self._build_ear(is_left=True)
        self.ear_right_img = self._build_ear(is_left=False)
        self._head_cache: dict[tuple[str, int, int, int], Image.Image] = {}

    def _build_tail(self) -> Image.Image:
        p = self.palette
        img = Image.new("RGBA", (150, 120), (0, 0, 0, 0))
        _cel_ellipse(img, (12, 22, 134, 98), p.body, p.body_shadow, p.body_highlight, p.outline, 6)
        ImageDraw.Draw(img).ellipse((24, 38, 66, 76), fill=(*p.belly, 180))
        return self._down(img)

    def _down(self, img: Image.Image) -> Image.Image:
        tw = max(1, int(round(img.width * self.scale)))
        th = max(1, int(round(img.height * self.scale)))
        return img.resize((tw, th), Image.Resampling.LANCZOS)

    def _build_ear(self, is_left: bool) -> Image.Image:
        p = self.palette
        img = Image.new("RGBA", (150, 210), (0, 0, 0, 0))
        _cel_ellipse(img, (22, 16, 128, 196), p.body, p.body_shadow, p.body_highlight, p.outline, 6)
        ImageDraw.Draw(img).ellipse((48, 52, 102, 158), fill=(*p.body_shadow, 130))
        angle = 20 if is_left else -20
        img = img.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True)
        return self._down(img)

    def _build_arm(self, is_left: bool) -> Image.Image:
        p = self.palette
        # Arm canvas centered near top shoulder so rotation pivots cleanly
        img = Image.new("RGBA", (150, 220), (0, 0, 0, 0))
        _cel_ellipse(img, (34, 24, 116, 186), p.body, p.body_shadow, p.body_highlight, p.outline, 6)
        # Soft paw highlight
        ImageDraw.Draw(img).ellipse((54, 144, 96, 174), fill=(*p.belly, 165))
        return self._down(img)

    def _build_foot(self) -> Image.Image:
        p = self.palette
        img = Image.new("RGBA", (120, 88), (0, 0, 0, 0))
        _cel_ellipse(img, (12, 12, 108, 76), p.body, p.body_shadow, p.body_highlight, p.outline, 6)
        return self._down(img)

    def _build_torso(self) -> Image.Image:
        p = self.palette
        W, H = 360, 340
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        _cel_ellipse(img, (32, 20, 328, 312), p.body, p.body_shadow, p.body_highlight, p.outline, 7)
        _cel_ellipse(img, (86, 76, 274, 282), p.belly, p.belly_shadow, (255, 255, 255), None, 0)

        acc = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ad = ImageDraw.Draw(acc)
        if p.accessory_kind == "scarf":
            ad.rounded_rectangle((46, 20, 314, 86), radius=30, fill=(*p.accessory, 255), outline=(*p.accessory_shadow, 255), width=6)
            ad.rounded_rectangle((208, 52, 278, 220), radius=18, fill=(*p.accessory, 255), outline=(*p.accessory_shadow, 255), width=6)
            for fx in range(218, 272, 12):
                ad.line([(fx, 220), (fx, 244)], fill=(*p.accessory_shadow, 255), width=5)
            for dx, dy in ((242, 92), (232, 138), (254, 182)):
                ad.ellipse((dx - 11, dy - 11, dx + 11, dy + 11), fill=(*p.accessory_detail, 255))
        elif p.accessory_kind == "collar":
            # Soft knitted sage collar + daisy pin
            ad.chord((56, -8, 304, 110), 10, 170, fill=(*p.accessory, 255), outline=(*p.accessory_shadow, 255), width=6)
            # Tiny daisy pin on collar
            cx, cy = 228, 72
            for ang in range(0, 360, 60):
                px = cx + int(round(math.cos(math.radians(ang)) * 12))
                py = cy + int(round(math.sin(math.radians(ang)) * 12))
                ad.ellipse((px - 7, py - 7, px + 7, py + 7), fill=(255, 255, 255, 255))
            ad.ellipse((cx - 8, cy - 8, cx + 8, cy + 8), fill=(*p.accessory_detail, 255))
        elif p.accessory_kind == "vest":
            # Cozy vest lapels + cheerful bowtie
            ad.polygon([(64, 52), (128, 52), (108, 260), (48, 228)], fill=(*p.accessory, 255), outline=(*p.accessory_shadow, 255))
            ad.polygon([(296, 52), (232, 52), (252, 260), (312, 228)], fill=(*p.accessory, 255), outline=(*p.accessory_shadow, 255))
            # Bowtie
            ad.polygon([(140, 42), (176, 60), (140, 78)], fill=(*p.accessory_detail, 255), outline=(*p.accessory_shadow, 255))
            ad.polygon([(220, 42), (184, 60), (220, 78)], fill=(*p.accessory_detail, 255), outline=(*p.accessory_shadow, 255))
            ad.ellipse((168, 48, 192, 72), fill=(*p.accessory, 255), outline=(*p.accessory_shadow, 255), width=4)
        elif p.accessory_kind == "bandana":
            # Sunny bandana triangle + 3 white stars/dots
            ad.polygon([(62, 34), (298, 34), (180, 146)], fill=(*p.accessory, 255), outline=(*p.accessory_shadow, 255))
            ad.line([(62, 34), (298, 34), (180, 146), (62, 34)], fill=(*p.accessory_shadow, 255), width=6)
            for dx, dy in ((144, 64), (216, 64), (180, 102)):
                ad.ellipse((dx - 8, dy - 8, dx + 8, dy + 8), fill=(*p.accessory_detail, 255))
        elif p.accessory_kind == "shawl":
            # Cozy knitted floral shawl for grandma
            ad.chord((42, 6, 318, 156), 12, 168, fill=(*p.accessory, 255), outline=(*p.accessory_shadow, 255), width=6)
            for dx, dy in ((118, 92), (180, 114), (242, 92)):
                ad.ellipse((dx - 10, dy - 10, dx + 10, dy + 10), fill=(*p.accessory_detail, 255))
                ad.ellipse((dx - 4, dy - 4, dx + 4, dy + 4), fill=(240, 126, 134, 255))
        elif p.accessory_kind == "badge":
            # Friendly coat lapels + warm star name badge (teacher / doctor)
            ad.polygon([(58, 46), (132, 46), (112, 262), (46, 230)], fill=(*p.accessory, 255), outline=(*p.accessory_shadow, 255))
            ad.polygon([(302, 46), (228, 46), (248, 262), (314, 230)], fill=(*p.accessory, 255), outline=(*p.accessory_shadow, 255))
            ad.rounded_rectangle((236, 104, 286, 142), radius=10, fill=(*p.accessory_detail, 255), outline=(*p.outline, 255), width=4)

        img.alpha_composite(acc)
        return self._down(img)

    def get_head(self, emotion: EmotionType, viseme: int, blink: int, gaze_dx: int) -> Image.Image:
        """Return cached supersampled 2D cel-shaded head with expression, gaze, blink, and lip-sync."""
        key = (emotion, viseme, blink, gaze_dx)
        cached = self._head_cache.get(key)
        if cached is not None:
            return cached

        p = self.palette
        W, H = 380, 350
        canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        _cel_ellipse(canvas, (30, 46, 350, 328), p.body, p.body_shadow, p.body_highlight, p.outline, 7)

        # Cute top hair tuft
        td = ImageDraw.Draw(canvas)
        td.polygon([(174, 52), (188, 16), (206, 50)], fill=(*p.body, 255), outline=(*p.outline, 255))
        td.polygon([(196, 52), (214, 24), (222, 54)], fill=(*p.body_highlight, 255), outline=(*p.outline, 255))

        # Soft rosy cheeks
        blush = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        bd = ImageDraw.Draw(blush)
        bd.ellipse((62, 206, 126, 246), fill=(*p.cheek, 115))
        bd.ellipse((254, 206, 318, 246), fill=(*p.cheek, 115))
        blush = blush.filter(ImageFilter.GaussianBlur(radius=7))
        canvas.alpha_composite(blush)

        fd = ImageDraw.Draw(canvas)
        if p.has_freckles:
            fcol = (158, 102, 76, 220)
            for fx, fy in ((78, 214), (92, 224), (106, 216), (274, 216), (288, 224), (302, 214)):
                fd.ellipse((fx - 4, fy - 4, fx + 4, fy + 4), fill=fcol)

        # Cute button nose
        fd.ellipse((174, 202, 206, 222), fill=(*p.outline, 255))
        fd.ellipse((181, 206, 193, 213), fill=(255, 255, 255, 190))

        # Expressive eyebrows
        brow_w = 10 if p.thick_brows else 7
        brow_col = (*p.outline, 255)
        if emotion == "curious":
            fd.arc((94, 114, 150, 146), 195, 345, fill=brow_col, width=brow_w)
            fd.arc((230, 100, 286, 134), 195, 345, fill=brow_col, width=brow_w)
        elif emotion in ("surprised", "excited"):
            fd.arc((94, 96, 150, 130), 195, 345, fill=brow_col, width=brow_w)
            fd.arc((230, 96, 286, 130), 195, 345, fill=brow_col, width=brow_w)
        elif emotion == "sad":
            fd.line([(96, 136), (146, 118)], fill=brow_col, width=brow_w)
            fd.line([(234, 118), (284, 136)], fill=brow_col, width=brow_w)
        elif emotion == "sleepy":
            fd.line([(98, 134), (146, 128)], fill=brow_col, width=brow_w)
            fd.line([(234, 128), (282, 134)], fill=brow_col, width=brow_w)
        else:
            fd.arc((96, 116, 148, 148), 200, 340, fill=brow_col, width=brow_w)
            fd.arc((232, 116, 284, 148), 200, 340, fill=brow_col, width=brow_w)

        # Expressive 2D TV eyes (with sclera, gaze tracking, blinks, and happy arcs)
        effective_blink = 2 if blink == 2 else (1 if (blink == 1 or emotion == "sleepy") else 0)
        for idx_eye, cx in enumerate((124, 256)):
            cy = 178
            if emotion == "laughing":
                # Joyful '^ ^' laughing eyes
                fd.arc((cx - 28, cy - 16, cx + 28, cy + 20), 195, 345, fill=brow_col, width=8)
                continue
            if effective_blink == 2:
                fd.arc((cx - 28, cy - 6, cx + 28, cy + 22), 12, 168, fill=brow_col, width=8)
                continue

            # Crisp white sclera with colored outline (classic 2D TV cartoon clarity!)
            fd.ellipse((cx - 30, cy - 32, cx + 30, cy + 30), fill=(255, 255, 255, 255), outline=brow_col, width=5)
            # Iris + pupil shifted by gaze_dx (-7..+7)
            ix = cx + gaze_dx
            iy = cy + (2 if emotion == "sad" else 0)
            fd.ellipse((ix - 19, iy - 20, ix + 19, iy + 20), fill=(*p.iris, 255))
            fd.ellipse((ix - 12, iy - 13, ix + 12, iy + 13), fill=(30, 24, 20, 255))
            # Big lively cartoon catchlight
            fd.ellipse((ix - 11, iy - 15, ix - 1, iy - 5), fill=(255, 255, 255, 255))
            fd.ellipse((ix + 5, iy + 4, ix + 11, iy + 10), fill=(255, 255, 255, 210))

            if p.has_lashes:
                lash_dir = -1 if idx_eye == 0 else 1
                lx = cx + lash_dir * 26
                fd.line([(lx, cy - 16), (lx + lash_dir * 12, cy - 24)], fill=brow_col, width=5)
                fd.line([(lx + lash_dir * 2, cy - 4), (lx + lash_dir * 13, cy - 8)], fill=brow_col, width=5)

            if effective_blink == 1:
                fd.pieslice((cx - 32, cy - 34, cx + 32, cy + 20), 180, 360, fill=(*p.body, 255))
                fd.line([(cx - 30, cy - 6), (cx + 30, cy - 6)], fill=brow_col, width=6)

        if p.has_glasses:
            # Cozy round gold wire-rimmed glasses
            glass_col = (196, 148, 66, 255)
            fd.ellipse((84, 138, 164, 218), outline=glass_col, width=6)
            fd.ellipse((216, 138, 296, 218), outline=glass_col, width=6)
            fd.line([(164, 176), (216, 176)], fill=glass_col, width=6)

        # 5-Viseme Lip-Synced Cartoon Mouth
        m_out = (*p.outline, 255)
        m_in = (176, 68, 76, 255)
        m_tongue = (242, 134, 140, 255)
        if viseme <= 0:
            if emotion == "sad":
                fd.arc((158, 238, 222, 270), 195, 345, fill=m_out, width=7)
            elif emotion == "surprised":
                fd.ellipse((174, 234, 206, 266), fill=m_in, outline=m_out, width=6)
            elif emotion in ("happy", "excited", "laughing"):
                fd.arc((150, 216, 230, 264), 16, 164, fill=m_out, width=7)
            else:
                fd.arc((158, 222, 222, 258), 22, 158, fill=m_out, width=6)
        elif viseme == 1:
            # Narrow 'O/U'
            fd.ellipse((170, 230, 210, 262), fill=m_in, outline=m_out, width=6)
        elif viseme == 2:
            # Medium cheerful 'E/I'
            fd.chord((154, 220, 226, 268), 0, 180, fill=m_in, outline=m_out, width=6)
            fd.ellipse((172, 248, 208, 264), fill=m_tongue)
            fd.line([(154, 244), (226, 244)], fill=m_out, width=5)
        elif viseme == 3:
            # Wide 'A'
            fd.chord((148, 218, 232, 278), 0, 180, fill=m_in, outline=m_out, width=6)
            fd.ellipse((166, 254, 214, 274), fill=m_tongue)
            fd.line([(148, 248), (232, 248)], fill=m_out, width=5)
        else:
            # Expressive big open / laugh
            fd.ellipse((150, 224, 230, 282), fill=m_in, outline=m_out, width=6)
            fd.ellipse((166, 258, 214, 278), fill=m_tongue)
            # Hint of upper teeth for joyful cartoon clarity
            fd.chord((158, 222, 222, 244), 0, 180, fill=(255, 255, 255, 255))

        out = self._down(canvas)
        self._head_cache[key] = out
        return out


def compose_character_pose(
    rig: ArticulatedCharacterRig,
    *,
    t: float,
    beat_elapsed: float,
    is_speaking: bool,
    emotion: EmotionType,
    action: ActionType,
    viseme: int,
    blink: int,
    gaze_dx: int,
    facing_left: bool = False,
    action_duration: float = 2.0,
) -> tuple[Image.Image, int, int]:
    """Compose an articulated per-frame RGBA character pose with squash/stretch & limb motion.

    Returns (rgba_image, foot_offset_y, shadow_scale_pct).
    """
    s = rig.scale
    # Local canvas comfortably holds full limbs + jumps + ear sway
    cw = int(round(560 * s))
    ch = int(round(780 * s))
    pose = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    cx = cw // 2

    # Compute physics-inspired cartoon motion parameters
    jump_arc = 0.0
    walk_phase = 0.0
    squash_x = 1.0
    squash_y = 1.0
    head_tilt_deg = 0.0
    left_arm_deg = 12.0
    right_arm_deg = -12.0
    prep, pose_weight = action_envelope(beat_elapsed, action_duration)

    # Gentle living breathing + speech emphasis bounce
    breath = math.sin(t * 3.1)
    talk_pulse = (0.035 if viseme >= 3 else (0.018 if viseme >= 1 else 0.0)) if is_speaking else 0.0
    squash_y += breath * 0.016 + talk_pulse
    squash_x -= breath * 0.012 + talk_pulse * 0.7

    if action == "jump":
        # One anticipation, airborne arc and landing per dialogue beat.
        jump_time = min(0.85, max(0.30, action_duration * 0.55))
        u = max(0.0, min(1.0, (beat_elapsed - min(0.18, action_duration * 0.22)) / jump_time))
        jump_arc = 4.0 * u * (1.0 - u) * 46.0 * s
        landing_t = beat_elapsed - min(0.18, action_duration * 0.22) - jump_time
        landing = max(0.0, 1.0 - abs(landing_t - 0.06) / 0.10) if landing_t >= 0 else 0.0
        squash_y *= 1.0 - 0.10 * (prep + landing) + 0.045 * pose_weight
        squash_x *= 1.0 + 0.08 * (prep + landing) - 0.035 * pose_weight
        left_arm_deg = 12.0 + 52.0 * pose_weight
        right_arm_deg = -12.0 - 52.0 * pose_weight
        head_tilt_deg = 5.0 * pose_weight
    elif action == "wave":
        left_arm_deg = 16.0
        right_arm_deg = -12.0 + pose_weight * (-106.0 + math.sin(beat_elapsed * 8.0) * 18.0)
        head_tilt_deg = 6.0 * pose_weight
    elif action == "point":
        left_arm_deg = 14.0
        right_arm_deg = -12.0 - 66.0 * pose_weight
        head_tilt_deg = -4.0 * pose_weight
    elif action == "walk_in":
        walk_phase = min(1.0, beat_elapsed / 0.75)
        if walk_phase < 1.0:
            step = math.sin(beat_elapsed * 12.0) * math.sin(math.pi * walk_phase)
            jump_arc = abs(step) * 14.0 * s
            left_arm_deg = step * 30.0
            right_arm_deg = -step * 30.0
            head_tilt_deg = step * 4.0
    elif action == "nod":
        head_tilt_deg = math.sin(beat_elapsed * 8.0) * 7.5 * pose_weight
    elif action == "look_around":
        head_tilt_deg = math.sin(beat_elapsed * 2.4) * 8.0 * pose_weight
    elif action == "hug_lean":
        head_tilt_deg = 7.0 * pose_weight
        left_arm_deg = 12.0 + 30.0 * pose_weight
        right_arm_deg = -12.0 - 30.0 * pose_weight

    if is_speaking and action in ("idle", "nod", "look_around"):
        # Expressive talking hand gestures synced with speech energy
        gesture = math.sin(t * 6.5) * (18.0 if viseme >= 2 else 7.0)
        left_arm_deg += abs(gesture) * 0.25
        right_arm_deg -= abs(gesture) * 0.75
        head_tilt_deg += math.sin(t * 3.8) * 3.5

    # 0. Cute wagging tail behind body (wags rapidly when excited/laughing/jumping!)
    wag_speed = 15.0 if (emotion in ("excited", "laughing") or action == "jump") else 3.8
    wag_amp = 24.0 if (emotion in ("excited", "laughing") or action == "jump") else 8.0
    tail_deg = math.sin(t * wag_speed) * wag_amp
    tail_rot = rig.tail_img.rotate(tail_deg, resample=Image.Resampling.BICUBIC, expand=True)
    tail_y = int(round(564 * s)) - int(round(jump_arc))
    pose.alpha_composite(
        tail_rot,
        (cx - int(round(182 * s)) - (tail_rot.width - rig.tail_img.width) // 2, tail_y - (tail_rot.height - rig.tail_img.height) // 2),
    )

    # 1. Feet
    foot = rig.foot_img
    foot_y = int(round(654 * s)) - int(round(jump_arc * 0.65))
    stride_dx = int(round(math.sin(beat_elapsed * 12.0) * math.sin(math.pi * walk_phase) * 18 * s)) if (action == "walk_in" and walk_phase < 1.0) else 0
    pose.alpha_composite(foot, (cx - int(round(98 * s)) + stride_dx, foot_y))
    pose.alpha_composite(foot, (cx + int(round(12 * s)) - stride_dx, foot_y))

    # 2. Arms (behind torso, rotated smoothly)
    arm_y = int(round(418 * s)) - int(round(jump_arc))
    la = rig.arm_left_img.rotate(left_arm_deg, resample=Image.Resampling.BICUBIC, expand=True)
    ra = rig.arm_right_img.rotate(right_arm_deg, resample=Image.Resampling.BICUBIC, expand=True)
    pose.alpha_composite(la, (cx - int(round(176 * s)) - (la.width - rig.arm_left_img.width) // 2, arm_y - (la.height - rig.arm_left_img.height) // 2))
    pose.alpha_composite(ra, (cx + int(round(76 * s)) - (ra.width - rig.arm_right_img.width) // 2, arm_y - (ra.height - rig.arm_right_img.height) // 2))

    # 3. Torso with squash & stretch
    tw = max(1, int(round(rig.torso_img.width * squash_x)))
    th = max(1, int(round(rig.torso_img.height * squash_y)))
    torso = rig.torso_img.resize((tw, th), Image.Resampling.BILINEAR)
    torso_y = int(round(388 * s)) + (rig.torso_img.height - th) - int(round(jump_arc))
    pose.alpha_composite(torso, (cx - tw // 2, torso_y))

    # 4. Articulated Head + Delayed Ear Follow-Through
    ear_lag = math.sin((t - 0.12) * 4.2) * 6.0 + head_tilt_deg * 0.55
    head_base = rig.get_head(emotion=emotion, viseme=viseme if is_speaking else 0, blink=blink, gaze_dx=gaze_dx)

    # Assemble head + ears into a local sub-canvas so head_tilt rotates them together cleanly
    hcw = int(round(480 * s))
    hch = int(round(440 * s))
    head_grp = Image.new("RGBA", (hcw, hch), (0, 0, 0, 0))
    el = rig.ear_left_img.rotate(-ear_lag, resample=Image.Resampling.BICUBIC, expand=True)
    er = rig.ear_right_img.rotate(-ear_lag, resample=Image.Resampling.BICUBIC, expand=True)
    head_grp.alpha_composite(el, (int(round(62 * s)), int(round(18 * s))))
    head_grp.alpha_composite(er, (hcw - int(round(62 * s)) - er.width, int(round(18 * s))))
    head_grp.alpha_composite(head_base, ((hcw - head_base.width) // 2, int(round(82 * s))))

    if abs(head_tilt_deg) > 0.4:
        head_grp = head_grp.rotate(head_tilt_deg, resample=Image.Resampling.BICUBIC, expand=True)

    head_bob_y = int(round((rig.torso_img.height - th) * 0.8)) - int(round(jump_arc))
    head_x = cx - head_grp.width // 2
    head_y = int(round(78 * s)) + head_bob_y - (head_grp.height - hch) // 2
    pose.alpha_composite(head_grp, (head_x, head_y))

    if facing_left:
        pose = pose.transpose(Image.Transpose.FLIP_LEFT_RIGHT)

    shadow_scale = max(62, int(round(100 - (jump_arc / max(1.0, 50.0 * s)) * 32)))
    return pose, int(round(jump_arc)), shadow_scale


def write_dialogue_ass_subtitles(
    timed_beats: Sequence[TimedBeat],
    ass_path: Path,
) -> Path:
    """Write styled Hebrew RTL .ass subtitles synced to each dialogue beat with speaker colors."""
    style_lines = [
        "Style: StoryHe,Noto Sans Hebrew,38,&H00F8FAFC,&H000000FF,&H90101828,&HA8101828,"
        "1,0,0,0,100,100,0,0,3,11,0,2,64,64,30,177"
    ]
    for key, pal in CHARACTER_PALETTES.items():
        style_lines.append(
            f"Style: Cast_{key},Noto Sans Hebrew,38,{pal.subtitle_color_ass},&H000000FF,&H90101828,&HA8101828,"
            "1,0,0,0,100,100,0,0,3,11,0,2,64,64,30,177"
        )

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
        + "\n".join(style_lines)
        + "\n\n[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )

    events: list[str] = []
    for beat in timed_beats:
        chunks = _split_hebrew_subtitle_chunks(beat.text_he, max_words_per_chunk=8)
        dur = max(0.3, beat.end_sec - beat.start_sec)
        if not chunks:
            continue
        style_name = f"Cast_{beat.speaker}" if beat.speaker in CHARACTER_PALETTES else "StoryHe"
        total_chars = max(1, sum(len(c) for c in chunks))
        cursor = beat.start_sec + 0.03
        usable = max(0.25, dur - 0.06)
        for idx, chunk in enumerate(chunks):
            share = usable * (len(chunk) / total_chars)
            end = min(beat.end_sec, cursor + share) if idx < len(chunks) - 1 else beat.end_sec
            safe_text = chunk.replace("\n", " ").replace("{", "").replace("}", "")
            rtl_text = f"\u200f{safe_text}\u200f"
            events.append(
                f"Dialogue: 0,{_format_ass_time(cursor)},{_format_ass_time(end)},{style_name},,0,0,0,,{{\\fad(120,120)}}{rtl_text}"
            )
            cursor = end

    ass_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
    return ass_path


def _tint_character_for_time(pose_img: Image.Image, setting_time: SettingTimeType) -> Image.Image:
    """Apply subtle ambient time-of-day lighting tint strictly inside the character's alpha mask."""
    tint_map = {
        "morning": (255, 240, 195, 22),
        "sunset": (255, 194, 146, 30),
        "night": (110, 140, 210, 42),
    }
    rgba = tint_map.get(setting_time)
    if not rgba:
        return pose_img
    alpha_mask = pose_img.getchannel("A")
    tint_layer = Image.new("RGBA", pose_img.size, rgba)
    blended = Image.alpha_composite(pose_img, tint_layer)
    blended.putalpha(alpha_mask)
    return blended


def _paste_rgba(dst: Image.Image, src: Image.Image, xy: tuple[int, int] = (0, 0)) -> None:
    """Fast alpha-blended paste onto an RGB or RGBA canvas (strictly within src's bbox)."""
    if dst.mode == "RGB":
        dst.paste(src, xy, src)
    else:
        dst.alpha_composite(src, xy)


def _draw_emotion_badge(
    stage: Image.Image,
    anchor_x: int,
    anchor_y: int,
    t: float,
    emotion: EmotionType,
) -> None:
    """Draw cute floating 2D cartoon emotion accents on a tiny local patch (fast on CPU)."""
    if emotion not in ("excited", "laughing", "surprised", "curious", "sleepy"):
        return
    pw, ph = 128, 104
    overlay = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    bob = int(round(math.sin(t * 5.2) * 7.0))
    cx, cy = pw // 2, ph // 2 + 12

    if emotion in ("excited", "laughing"):
        for dx, dy, sz in ((-36, -18, 12), (40, -28, 10)):
            sx, sy = cx + dx, cy + dy
            pts = [
                (sx, sy - sz), (sx + sz // 3, sy - sz // 3),
                (sx + sz, sy), (sx + sz // 3, sy + sz // 3),
                (sx, sy + sz), (sx - sz // 3, sy + sz // 3),
                (sx - sz, sy), (sx - sz // 3, sy - sz // 3),
            ]
            d.polygon(pts, fill=(255, 224, 92, 235), outline=(214, 152, 34, 245))
        hx, hy = cx + 10, cy - 34
        d.ellipse((hx - 9, hy - 8, hx + 1, hy + 2), fill=(246, 122, 126, 235))
        d.ellipse((hx - 1, hy - 8, hx + 9, hy + 2), fill=(246, 122, 126, 235))
        d.polygon([(hx - 9, hy - 1), (hx + 9, hy - 1), (hx, hy + 11)], fill=(246, 122, 126, 235))
    elif emotion == "surprised":
        for ang_deg in (-55, -25, 5):
            rad = math.radians(ang_deg)
            x0 = cx + int(math.cos(rad) * 24)
            y0 = cy + int(math.sin(rad) * 24) - 20
            x1 = cx + int(math.cos(rad) * 44)
            y1 = cy + int(math.sin(rad) * 44) - 20
            d.line([(x0, y0), (x1, y1)], fill=(255, 214, 78, 240), width=5)
    elif emotion == "curious":
        sx, sy = cx + 32, cy - 22
        d.ellipse((sx - 10, sy - 10, sx + 10, sy + 10), fill=(255, 244, 186, 220), outline=(218, 174, 72, 240), width=3)
    elif emotion == "sleepy":
        sx, sy = cx + 28, cy - 24 - int((t * 14) % 18)
        d.ellipse((sx - 9, sy - 9, sx + 9, sy + 9), fill=(255, 238, 158, 210))
        d.ellipse((sx - 4, sy - 11, sx + 12, sy + 7), fill=(0, 0, 0, 0))

    _paste_rgba(stage, overlay, (anchor_x - cx, anchor_y + bob - cy))


def infer_scene_prop(text_he: str = "", image_prompt_en: str = "", setting_time: SettingTimeType = "day") -> ScenePropType:
    """Infer a lively animated 2D foreground/midground prop matching the scene's story."""
    combined = f"{text_he} {image_prompt_en}".lower()
    if any(w in combined for w in ("פרפר", "butterfly", "butterflies")):
        return "butterfly"
    if any(w in combined for w in ("בועות", "אמבטי", "סבון", "bubble", "bath")):
        return "bubbles"
    if any(w in combined for w in ("גשם", "רעמים", "מטרי", "rain", "storm")):
        return "rain"
    if any(w in combined for w in ("כדור", "לשחק", "משחק", "ball", "play")):
        return "ball"
    if setting_time == "night" or any(w in combined for w in ("כוכב", "ירח", "לילה", "star", "moon", "night")):
        return "stars_moon"
    if any(w in combined for w in ("פרח", "גינה", "יער", "טבע", "flower", "garden", "meadow", "park")):
        return "flowers"
    return "none"


def _draw_animated_prop(stage: Image.Image, prop: ScenePropType, t: float, scene_number: int) -> None:
    """Draw a living 2D cel-shaded interactive prop onto the scene."""
    if prop == "none":
        return
    overlay = Image.new("RGBA", stage.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)

    if prop == "butterfly":
        # Graceful figure-8 fluttering butterfly with flapping wings
        bx = int(VIDEO_WIDTH * 0.50 + math.sin(t * 1.1 + scene_number) * 260)
        by = int(210 + math.sin(t * 2.2) * 58)
        flap = 0.35 + 0.65 * abs(math.sin(t * 13.0))
        w_span = int(round(26 * flap))
        # Left & right coral-gold wings
        d.ellipse((bx - w_span - 8, by - 20, bx - 2, by + 6), fill=(252, 168, 92, 245), outline=(146, 76, 36, 255), width=3)
        d.ellipse((bx + 2, by - 20, bx + w_span + 8, by + 6), fill=(252, 168, 92, 245), outline=(146, 76, 36, 255), width=3)
        d.ellipse((bx - int(w_span * 0.7) - 5, by + 2, bx - 2, by + 18), fill=(255, 218, 108, 245), outline=(146, 76, 36, 255), width=2)
        d.ellipse((bx + 2, by + 2, bx + int(w_span * 0.7) + 5, by + 18), fill=(255, 218, 108, 245), outline=(146, 76, 36, 255), width=2)
        d.ellipse((bx - 4, by - 14, bx + 4, by + 14), fill=(92, 54, 34, 255))

    elif prop == "bubbles":
        for k in range(8):
            bx = int((140 + k * 145 + math.sin(t * 1.4 + k) * 32) % (VIDEO_WIDTH - 80)) + 40
            by = int((VIDEO_HEIGHT - ((t * (48 + k * 7) + k * 95) % (VIDEO_HEIGHT + 40))))
            rad = 14 + (k % 3) * 7
            d.ellipse((bx - rad, by - rad, bx + rad, by + rad), fill=(204, 240, 255, 78), outline=(255, 255, 255, 195), width=3)
            d.ellipse((bx - rad // 2, by - rad // 2, bx - rad // 6, by - rad // 6), fill=(255, 255, 255, 220))

    elif prop == "rain":
        for k in range(28):
            rx = int((k * 53 + (t * 180 + k * 37)) % VIDEO_WIDTH)
            ry = int((k * 41 + t * 520) % VIDEO_HEIGHT)
            d.line([(rx, ry), (rx - 8, ry + 22)], fill=(176, 216, 248, 165), width=3)

    elif prop == "stars_moon":
        # Cozy glowing crescent moon in upper-left sky + twinkling stars
        mx, my = 152, 108
        d.ellipse((mx - 44, my - 44, mx + 44, my + 44), fill=(255, 240, 174, 235))
        d.ellipse((mx - 22, my - 50, mx + 52, my + 34), fill=(0, 0, 0, 0))
        for k, (sx, sy) in enumerate(((320, 88), (520, 64), (780, 96), (1040, 74), (1140, 140))):
            sz = int(9 + 5 * (0.5 + 0.5 * math.sin(t * 3.4 + k * 1.3)))
            pts = [
                (sx, sy - sz), (sx + sz // 3, sy - sz // 3),
                (sx + sz, sy), (sx + sz // 3, sy + sz // 3),
                (sx, sy + sz), (sx - sz // 3, sy + sz // 3),
                (sx - sz, sy), (sx - sz // 3, sy - sz // 3),
            ]
            d.polygon(pts, fill=(255, 246, 196, 225))

    elif prop == "ball":
        # Cheerful bouncing pastel ball in foreground-center
        cycle = (t * 1.65) % 1.0
        bounce_y = int(round(math.sin(cycle * math.pi) * 68))
        bx = int(VIDEO_WIDTH * 0.50 + math.sin(t * 0.9) * 34)
        by = VIDEO_HEIGHT - 122 - bounce_y
        rad = 26
        d.ellipse((bx - rad, by - rad, bx + rad, by + rad), fill=(248, 128, 104, 255), outline=(148, 64, 48, 255), width=4)
        d.chord((bx - rad, by - rad, bx + rad, by + rad), 20, 160, fill=(252, 214, 96, 255))
        d.ellipse((bx - 12, by - 14, bx - 2, by - 4), fill=(255, 255, 255, 190))

    elif prop == "flowers":
        # Swaying garden daisies near lower-left and lower-right edges
        for idx_f, (fx, fy, petal_col) in enumerate((
            (92, VIDEO_HEIGHT - 64, (255, 244, 178)),
            (158, VIDEO_HEIGHT - 54, (255, 198, 212)),
            (VIDEO_WIDTH - 102, VIDEO_HEIGHT - 62, (255, 244, 178)),
            (VIDEO_WIDTH - 166, VIDEO_HEIGHT - 52, (198, 232, 255)),
        )):
            sway = int(round(math.sin(t * 2.4 + idx_f) * 6))
            d.line([(fx, fy + 38), (fx + sway, fy)], fill=(84, 154, 88, 240), width=5)
            for ang in range(0, 360, 60):
                px = fx + sway + int(round(math.cos(math.radians(ang)) * 11))
                py = fy + int(round(math.sin(math.radians(ang)) * 11))
                d.ellipse((px - 6, py - 6, px + 6, py + 6), fill=(*petal_col, 245))
            d.ellipse((fx + sway - 7, fy - 7, fx + sway + 7, fy + 7), fill=(252, 202, 74, 255))

    _paste_rgba(stage, overlay, (0, 0))


def _draw_foreground_parallax(
    stage: Image.Image,
    cam_cx: float,
    t: float,
    setting_time: SettingTimeType,
) -> None:
    """Draw soft multiplane foreground framing tufts at bottom corners moving faster than camera."""
    overlay = Image.new("RGBA", stage.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    # Parallax shift moves 1.4x opposite camera pan for studio multiplane depth
    px_shift = int(round(-(cam_cx - VIDEO_WIDTH * 0.5) * 0.42))
    sway = int(round(math.sin(t * 2.1) * 5))
    leaf_rgb = (68, 108, 86) if setting_time == "night" else (98, 166, 92)
    leaf_hi = (88, 134, 108) if setting_time == "night" else (126, 196, 114)

    # Bottom-left and bottom-right rounded framing grass/foliage tufts (never blocking center subtitles)
    for base_x, side in ((16, -1), (VIDEO_WIDTH - 16, 1)):
        gx = base_x + px_shift
        for off_x, h_b, col in ((0, 74, leaf_rgb), (-side * 42, 56, leaf_hi), (-side * 80, 42, leaf_rgb)):
            bx = gx + off_x
            d.ellipse((bx - 42 + sway, VIDEO_HEIGHT - h_b, bx + 42 + sway, VIDEO_HEIGHT + 28), fill=(*col, 205))
    stage.alpha_composite(overlay)


def _apply_atmosphere_overlay(
    frame: Image.Image,
    t: float,
    setting_time: SettingTimeType,
    particles: list[tuple[int, int, int, float, float]],
) -> None:
    """Draw subtle alpha-composited living-world atmosphere (sunbeams, petals, or night fireflies)."""
    overlay = Image.new("RGBA", frame.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    if setting_time == "night":
        for sx, sy, rad, spd, phase in particles:
            px = int((sx + math.sin(t * spd + phase) * 26) % VIDEO_WIDTH)
            py = int((sy - t * (10 * spd) + math.cos(t * spd + phase) * 12) % (VIDEO_HEIGHT - 140))
            alpha = int(85 + 125 * (0.5 + 0.5 * math.sin(t * 2.8 * spd + phase)))
            draw.ellipse((px - rad - 4, py - rad - 4, px + rad + 4, py + rad + 4), fill=(255, 234, 150, alpha // 3))
            draw.ellipse((px - rad, py - rad, px + rad, py + rad), fill=(255, 248, 206, alpha))
    elif setting_time in ("morning", "sunset"):
        # Soft translucent diagonal sunbeam glow + drifting light motes
        beam_alpha = int(26 + 8 * math.sin(t * 0.9))
        beam_rgb = (255, 240, 185) if setting_time == "morning" else (255, 204, 154)
        draw.polygon([(80, 0), (340, 0), (620, VIDEO_HEIGHT), (220, VIDEO_HEIGHT)], fill=(*beam_rgb, beam_alpha))
        draw.polygon([(460, 0), (610, 0), (880, VIDEO_HEIGHT), (660, VIDEO_HEIGHT)], fill=(*beam_rgb, beam_alpha // 2))
        for sx, sy, rad, spd, phase in particles[:7]:
            px = int((sx + t * (14 * spd) + math.sin(t * spd + phase) * 18) % VIDEO_WIDTH)
            py = int((sy + math.cos(t * spd + phase) * 14) % (VIDEO_HEIGHT - 180))
            alpha = int(65 + 75 * (0.5 + 0.5 * math.sin(t * 2.0 + phase)))
            draw.ellipse((px - rad, py - rad, px + rad, py + rad), fill=(255, 250, 220, alpha))
    else:
        # Daytime: delicate drifting pollen/sparkles
        for sx, sy, rad, spd, phase in particles[:6]:
            px = int((sx + t * (12 * spd) + math.sin(t * spd + phase) * 20) % VIDEO_WIDTH)
            py = int((sy + math.sin(t * 1.1 + phase) * 16) % (VIDEO_HEIGHT - 180))
            alpha = int(55 + 65 * (0.5 + 0.5 * math.sin(t * 2.2 + phase)))
            draw.ellipse((px - rad, py - rad, px + rad, py + rad), fill=(255, 252, 232, alpha))
    _paste_rgba(frame, overlay, (0, 0))


def create_cartoon_tv_scene_clip(
    background_image_path: Path,
    audio_path: Path,
    total_duration: float,
    timed_beats: Sequence[TimedBeat],
    output_path: Path,
    scene_number: int,
    ffmpeg_bin: str,
    setting_time: SettingTimeType = "day",
    image_prompt_en: str = "",
    show_subtitles: bool = False,
    cinematic_motion: bool = True,
    cinematic_move: str = 'push_in',
) -> Path:
    """Render a living 720p/24fps multi-character 2D TV cartoon scene clip with camera cuts & lip-sync."""
    # Animate on twos (12 unique poses/sec -> 24fps TV output) by default for authentic 2D feel & 2x Render Free speed
    render_fps = max(8, min(VIDEO_FPS, int(os.getenv("CARTOON_RENDER_FPS", "12"))))
    total_frames = max(1, int(round(total_duration * render_fps)))
    visemes = extract_viseme_envelope(audio_path, fps=render_fps, total_frames=total_frames)
    combined_he = " ".join(b.text_he for b in timed_beats)
    scene_prop = infer_scene_prop(combined_he, image_prompt_en, setting_time=setting_time)
    outdoor = any(word in image_prompt_en.lower() for word in (
        "garden", "forest", "park", "meadow", "outdoor", "יער", "גינה", "פארק"
    ))

    # Pre-render static parallax tuft sprites once per scene (Render-Free CPU speedup)
    leaf_rgb = (68, 108, 86) if setting_time == "night" else (98, 166, 92)
    leaf_hi = (88, 134, 108) if setting_time == "night" else (126, 196, 114)
    tuft_left = Image.new("RGBA", (200, 110), (0, 0, 0, 0))
    tld = ImageDraw.Draw(tuft_left)
    tld.ellipse((0, 36, 92, 138), fill=(*leaf_rgb, 205))
    tld.ellipse((46, 54, 134, 138), fill=(*leaf_hi, 205))
    tld.ellipse((86, 68, 168, 138), fill=(*leaf_rgb, 205))
    tuft_right = tuft_left.transpose(Image.Transpose.FLIP_LEFT_RIGHT)

    # Pre-render static diagonal sunbeam overlay once per scene
    static_sunbeam: Optional[Image.Image] = None
    if setting_time in ("morning", "sunset"):
        static_sunbeam = Image.new("RGBA", (VIDEO_WIDTH, VIDEO_HEIGHT), (0, 0, 0, 0))
        sbd = ImageDraw.Draw(static_sunbeam)
        beam_rgb = (255, 240, 185) if setting_time == "morning" else (255, 204, 154)
        sbd.polygon([(80, 0), (340, 0), (620, VIDEO_HEIGHT), (220, VIDEO_HEIGHT)], fill=(*beam_rgb, 28))
        sbd.polygon([(460, 0), (610, 0), (880, VIDEO_HEIGHT), (660, VIDEO_HEIGHT)], fill=(*beam_rgb, 15))

    # Determine on-stage cast (always keep hero + co-star if present)
    non_narrator_speakers: list[str] = []
    for b in timed_beats:
        if b.speaker in CHARACTER_PALETTES and b.speaker not in non_narrator_speakers:
            non_narrator_speakers.append(b.speaker)
    if not non_narrator_speakers:
        non_narrator_speakers = ["hero"]
    elif "hero" not in non_narrator_speakers and len(non_narrator_speakers) == 1:
        non_narrator_speakers.insert(0, "hero")

    stage_cast = non_narrator_speakers[:2]
    rigs: dict[str, ArticulatedCharacterRig] = {
        sp: ArticulatedCharacterRig(CHARACTER_PALETTES[sp], base_height=370) for sp in stage_cast
    }

    # Stage positions in virtual 1280x720 stage coordinates (before camera zoom/crop)
    if len(stage_cast) == 2:
        # Co-star on left facing right, hero on right facing left (conversational staging)
        left_char = stage_cast[1] if stage_cast[0] == "hero" else stage_cast[0]
        right_char = "hero" if stage_cast[0] == "hero" else stage_cast[1]
        stage_slots = [
            (left_char, int(VIDEO_WIDTH * 0.30), False),
            (right_char, int(VIDEO_WIDTH * 0.70), True),
        ]
    else:
        solo_char = stage_cast[0]
        solo_x = int(VIDEO_WIDTH * (0.36 if scene_number % 2 == 1 else 0.64))
        stage_slots = [(solo_char, solo_x, scene_number % 2 == 0)]

    # Oversized painted 2D background canvas for crisp TV zoom/pan + parallax
    bg_w, bg_h = 1600, 900
    with Image.open(background_image_path) as raw_bg:
        bg_base = raw_bg.convert("RGB").resize((bg_w, bg_h), Image.Resampling.LANCZOS)

    # Soft ground contact shadow template
    shadow_base = Image.new("RGBA", (220, 56), (0, 0, 0, 0))
    ImageDraw.Draw(shadow_base).ellipse((24, 12, 196, 44), fill=(22, 34, 52, 95))
    shadow_base = shadow_base.filter(ImageFilter.GaussianBlur(radius=9))

    particles = [
        (
            ((scene_number * 101 + k * 149) % (VIDEO_WIDTH - 80)) + 40,
            ((scene_number * 67 + k * 89) % (VIDEO_HEIGHT - 200)) + 40,
            3 + (k % 3),
            0.7 + (k % 5) * 0.22,
            k * 0.85,
        )
        for k in range(12)
    ]

    ass_path = output_path.with_suffix(".ass")
    fps_filter = f"fps={VIDEO_FPS}," if render_fps != VIDEO_FPS else ""
    if show_subtitles:
        write_dialogue_ass_subtitles(timed_beats, ass_path)
        escaped_ass = _escape_ffmpeg_filter_path(ass_path)
        vf = f"{fps_filter}ass='{escaped_ass}',format=yuv420p"
    else:
        vf = f"{fps_filter}format=yuv420p"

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
        str(render_fps),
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
        "-t",
        f"{total_duration:.3f}",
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

    def _active_beat_at(sec: float) -> TimedBeat:
        for b in reversed(timed_beats):
            if b.start_sec <= sec:
                return b
        return timed_beats[0]

    previous_camera: Optional[Camera] = None
    transition_camera: Optional[Camera] = None
    previous_beat: Optional[TimedBeat] = None

    with tempfile.TemporaryFile(mode="w+b") as stderr_file:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=stderr_file)
        assert proc.stdin is not None
        try:
            for f_idx in range(total_frames):
                t = f_idx / render_fps
                beat = _active_beat_at(t)
                beat_elapsed = max(0.0, t - beat.start_sec)
                beat_dur = max(0.3, beat.end_sec - beat.start_sec)
                beat_prog = min(1.0, beat_elapsed / beat_dur)
                in_speech_window = beat.start_sec <= t <= beat.end_sec
                cur_viseme = visemes[f_idx] if (in_speech_window and f_idx < len(visemes)) else 0

                # Cut when the shot changes. Ease only within a continuous composition.
                cam_zoom = 1.02 + 0.025 * smoothstep(beat_prog)
                cam_cx = VIDEO_WIDTH * 0.5
                cam_cy = VIDEO_HEIGHT * 0.48
                slot_x_map = {sp: sx for sp, sx, _ in stage_slots}
                active_speaker_x = slot_x_map.get(beat.speaker, VIDEO_WIDTH * 0.5)
                other_chars = [sp for sp, _, _ in stage_slots if sp != beat.speaker]
                listener_x = slot_x_map.get(other_chars[0], VIDEO_WIDTH * 0.5) if other_chars else active_speaker_x

                if beat.camera_shot == "closeup" and beat.speaker in slot_x_map:
                    cam_zoom = 1.34 + 0.045 * smoothstep(beat_prog)
                    cam_cx = active_speaker_x
                    cam_cy = VIDEO_HEIGHT * 0.62
                elif beat.camera_shot == "reaction" and other_chars:
                    cam_zoom = 1.28 + 0.035 * smoothstep(beat_prog)
                    cam_cx = listener_x
                    cam_cy = VIDEO_HEIGHT * 0.60
                elif beat.camera_shot == "two_shot":
                    cam_zoom = 1.10 + 0.025 * smoothstep(beat_prog)
                    cam_cx = VIDEO_WIDTH * 0.5
                    cam_cy = VIDEO_HEIGHT * 0.55
                if cinematic_motion:
                    travel = smoothstep(t / max(0.3, total_duration))
                    if cinematic_move == 'push_in':
                        cam_zoom *= 1.0 + 0.035 * travel
                    elif cinematic_move == 'pull_back':
                        cam_zoom *= 1.035 - 0.035 * travel
                    elif cinematic_move in ('track_left', 'track_right'):
                        cam_cx += (travel - 0.5) * (34 if cinematic_move == 'track_right' else -34)
                    # A gentle travelling camera continues through quiet beats.
                    cam_zoom *= 1.0 + 0.012 * (1.0 - math.cos(t * 0.65))
                    cam_cx += 7.0 * math.sin(t * 0.43 + scene_number * 0.7)
                    cam_cy += 3.0 * math.sin(t * 0.51)
                target_camera = Camera(cam_zoom, cam_cx, cam_cy)
                if beat is not previous_beat:
                    same_setup = (previous_beat is not None and
                                  previous_beat.camera_shot == beat.camera_shot and
                                  (beat.camera_shot in ("wide", "two_shot") or
                                   previous_beat.speaker == beat.speaker))
                    transition_camera = previous_camera if (same_setup or cinematic_motion) else None
                    previous_beat = beat
                camera = (blend_camera(transition_camera, target_camera, beat_elapsed,
                                       duration=0.48 if cinematic_motion else 0.30)
                          if transition_camera is not None else target_camera)
                previous_camera = camera
                cam_zoom, cam_cx, cam_cy = camera.zoom, camera.x, camera.y

                # 1. Compose virtual 1280x720 stage with subtle parallax background
                bg_shift_x = int((cam_cx - VIDEO_WIDTH * 0.5) * 0.25)
                bg_crop_w = int(round(bg_w / (1.0 + (cam_zoom - 1.0) * 0.65)))
                bg_crop_h = int(round(bg_h / (1.0 + (cam_zoom - 1.0) * 0.65)))
                bx0 = max(0, min(bg_w - bg_crop_w, (bg_w - bg_crop_w) // 2 + bg_shift_x))
                by0 = max(0, min(bg_h - bg_crop_h, (bg_h - bg_crop_h) // 2))
                stage = bg_base.crop((bx0, by0, bx0 + bg_crop_w, by0 + bg_crop_h)).resize(
                    (VIDEO_WIDTH, VIDEO_HEIGHT), Image.Resampling.BILINEAR
                )
                # Story props sit behind the cast, so they cannot cover faces or hands.
                _draw_animated_prop(stage, scene_prop, t=t, scene_number=scene_number)

                # 2. Composite articulated characters onto stage
                ground_y = VIDEO_HEIGHT - 84
                for slot_idx, (char_id, base_x, facing_left) in enumerate(stage_slots):
                    rig = rigs[char_id]
                    is_speaker = (char_id == beat.speaker) and in_speech_window
                    # Natural staggered blinking per character
                    blink = blink_level(t, slot_idx)

                    # Eye-gaze: look toward partner when conversing
                    if beat.action == "look_around" and is_speaker:
                        gaze_dx = int(round(math.sin(t * 2.8) * 6))
                    elif len(stage_slots) == 2:
                        # Before horizontal flip, +6 looks right (toward center)
                        gaze_dx = 6
                    else:
                        gaze_dx = 0

                    # Reactive listener expression & subtle nods
                    char_emotion: EmotionType = beat.emotion if is_speaker else (
                        "happy" if beat.emotion in ("happy", "excited", "laughing") else
                        "curious" if beat.emotion in ("curious", "surprised") else
                        "calm"
                    )
                    char_action: ActionType = beat.action if is_speaker else (
                        "nod" if (in_speech_window and (f_idx // 36) % 2 == 1) else "idle"
                    )

                    # Walk-in entrance slide OR real walk-together hug in hug_lean!
                    slide_dx = 0
                    if char_action == "walk_in" and beat_elapsed < 0.75:
                        rem = 1.0 - smoothstep(beat_elapsed / 0.75)
                        slide_dx = int(round((-1 if not facing_left else 1) * rem * 180))
                    elif beat.action == "hug_lean" and len(stage_slots) == 2:
                        hug_prog = min(1.0, beat_elapsed / 0.55)
                        target_x = int(VIDEO_WIDTH * (0.43 if slot_idx == 0 else 0.57))
                        slide_dx = int(round((target_x - base_x) * hug_prog))
                        char_action = "hug_lean"

                    pose_img, _jump_h, sh_pct = compose_character_pose(
                        rig,
                        t=t + slot_idx * 0.4,
                        beat_elapsed=beat_elapsed,
                        is_speaking=is_speaker,
                        emotion=char_emotion,
                        action=char_action,
                        viseme=cur_viseme if is_speaker else 0,
                        blink=blink,
                        gaze_dx=gaze_dx,
                        facing_left=facing_left,
                        action_duration=beat_dur,
                    )

                    # Scale character to match camera zoom around cam_cx/cam_cy
                    scaled_w = max(1, int(round(pose_img.width * cam_zoom)))
                    scaled_h = max(1, int(round(pose_img.height * cam_zoom)))
                    if abs(cam_zoom - 1.0) > 0.02:
                        pose_draw = pose_img.resize((scaled_w, scaled_h), Image.Resampling.BILINEAR)
                    else:
                        pose_draw = pose_img

                    # Project stage coords through camera
                    proj_x = int(round(VIDEO_WIDTH * 0.5 + (base_x + slide_dx - cam_cx) * cam_zoom))
                    proj_ground_y = int(round(VIDEO_HEIGHT * 0.5 + (ground_y - cam_cy) * cam_zoom))

                    # Contact shadow
                    sw = max(1, int(round(shadow_base.width * rig.scale * 1.15 * cam_zoom * (sh_pct / 100.0))))
                    sh = max(1, int(round(shadow_base.height * rig.scale * 1.15 * cam_zoom * (sh_pct / 100.0))))
                    sh_img = shadow_base.resize((sw, sh), Image.Resampling.BILINEAR)
                    _paste_rgba(stage, sh_img, (proj_x - sw // 2, proj_ground_y - sh // 2))

                    # Character body anchored cleanly to ground shadow with ambient time-of-day tint
                    pose_draw = _tint_character_for_time(pose_draw, setting_time)
                    draw_x = proj_x - pose_draw.width // 2
                    draw_y = proj_ground_y - int(round(pose_draw.height * 0.92))
                    _paste_rgba(stage, pose_draw, (draw_x, draw_y))

                    if is_speaker or beat.action == "hug_lean":
                        _draw_emotion_badge(
                            stage,
                            anchor_x=proj_x,
                            anchor_y=draw_y + int(round(pose_draw.height * 0.14)),
                            t=t,
                            emotion="excited" if beat.action == "hug_lean" else char_emotion,
                        )

                # 3. Living interactive prop + fast cached parallax tufts + sunbeam
                px_shift = int(round(-(cam_cx - VIDEO_WIDTH * 0.5) * 0.42))
                sway = int(round(math.sin(t * 2.1) * 4))
                if outdoor:
                    _paste_rgba(stage, tuft_left, (-24 + px_shift + sway, VIDEO_HEIGHT - 108))
                    _paste_rgba(stage, tuft_right, (VIDEO_WIDTH - 176 + px_shift + sway, VIDEO_HEIGHT - 108))
                if static_sunbeam is not None:
                    _paste_rgba(stage, static_sunbeam, (0, 0))
                elif setting_time == "night":
                    _apply_atmosphere_overlay(stage, t=t, setting_time=setting_time, particles=particles)

                proc.stdin.write(stage.tobytes())

            proc.stdin.close()
            ret = proc.wait()
            stderr_file.seek(0)
            stderr_out = stderr_file.read().decode("utf-8", errors="replace")
            if ret != 0:
                raise RuntimeError(f"שגיאת FFmpeg ברינדור אנימציית TV לסצנה {scene_number}: {stderr_out[-600:]}")
        finally:
            if proc.stdin and not proc.stdin.closed:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
            ass_path.unlink(missing_ok=True)

    return output_path


def _paint_bumper_backdrop(kind: Literal["intro", "outro"]) -> Image.Image:
    """Paint a warm, clean 2D TV cartoon sky & rolling meadow backdrop for intro/outro bumpers."""
    bg = Image.new("RGBA", (VIDEO_WIDTH, VIDEO_HEIGHT), (0, 0, 0, 0))
    d = ImageDraw.Draw(bg)

    if kind == "intro":
        # Cheerful sunlit pastel sky gradient
        top_rgb = (132, 206, 248)
        bot_rgb = (224, 244, 255)
        hill_far = (158, 218, 146)
        hill_near = (126, 198, 118)
    else:
        # Cozy golden-lavender twilight sky gradient
        top_rgb = (138, 134, 206)
        bot_rgb = (252, 204, 168)
        hill_far = (114, 152, 134)
        hill_near = (92, 134, 116)

    for y in range(VIDEO_HEIGHT):
        frac = y / max(1, VIDEO_HEIGHT - 1)
        r = int(top_rgb[0] + (bot_rgb[0] - top_rgb[0]) * frac)
        g = int(top_rgb[1] + (bot_rgb[1] - top_rgb[1]) * frac)
        b = int(top_rgb[2] + (bot_rgb[2] - top_rgb[2]) * frac)
        d.line([(0, y), (VIDEO_WIDTH, y)], fill=(r, g, b, 255))

    # Soft sun / warm glow disc
    sun_layer = Image.new("RGBA", (VIDEO_WIDTH, VIDEO_HEIGHT), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sun_layer)
    if kind == "intro":
        sd.ellipse((980, 38, 1160, 218), fill=(255, 244, 178, 220))
        sd.ellipse((950, 8, 1190, 248), fill=(255, 246, 196, 85))
    else:
        sd.ellipse((540, 290, 740, 490), fill=(255, 226, 168, 190))
    bg.alpha_composite(sun_layer)

    # Rolling hills
    d.ellipse((-220, 430, 860, 860), fill=(*hill_far, 255))
    d.ellipse((440, 410, 1520, 860), fill=(*hill_near, 255))
    d.rectangle((0, 580, VIDEO_WIDTH, VIDEO_HEIGHT), fill=(*hill_near, 255))
    return bg


def _write_bumper_ass(
    headline_he: str,
    subline_he: str,
    duration: float,
    ass_path: Path,
) -> Path:
    """Write an animated Hebrew RTL TV title card .ass file."""
    safe_head = (headline_he or "").replace("\n", " ").replace("{", "").replace("}", "").strip()
    safe_sub = (subline_he or "").replace("\n", " ").replace("{", "").replace("}", "").strip()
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
        "Style: TvTitle,Noto Sans Hebrew,68,&H00FFFFFF,&H000000FF,&H0054341E,&H801A2438,"
        "1,0,0,0,100,100,0,0,1,5,3,8,60,60,64,177\n"
        "Style: TvSub,Noto Sans Hebrew,40,&H00FFF8DC,&H000000FF,&H90182438,&HA0182438,"
        "1,0,0,0,100,100,0,0,3,12,0,8,80,80,154,177\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    events = [
        f"Dialogue: 0,0:00:00.20,{_format_ass_time(duration - 0.15)},TvTitle,,0,0,0,,{{\\fad(260,260)}}\u200f{safe_head}\u200f"
    ]
    if safe_sub:
        events.append(
            f"Dialogue: 0,0:00:00.55,{_format_ass_time(duration - 0.15)},TvSub,,0,0,0,,{{\\fad(260,260)}}\u200f{safe_sub}\u200f"
        )
    ass_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
    return ass_path


def create_series_bumper_clip(
    *,
    kind: Literal["intro", "outro"],
    episode_title: str,
    output_path: Path,
    work_dir: Path,
    ffmpeg_bin: str,
) -> Path:
    """Render an animated 3.6s 2D TV series intro or outro bumper with original jingle ($0)."""
    duration = 3.6
    total_frames = int(round(duration * VIDEO_FPS))

    jingle_path = work_dir / f"bumper_{kind}_jingle.wav"
    synthesize_theme_jingle(jingle_path, kind=kind)

    backdrop = _paint_bumper_backdrop(kind)
    ass_path = output_path.with_suffix(".ass")
    if kind == "intro":
        _write_bumper_ass("עולם הקטנטנים", episode_title, duration, ass_path)
        cast_slots = [
            ("mom", int(VIDEO_WIDTH * 0.25), False, "wave"),
            ("hero", int(VIDEO_WIDTH * 0.50), False, "jump"),
            ("dad", int(VIDEO_WIDTH * 0.75), True, "wave"),
        ]
    else:
        _write_bumper_ass("להתראות בפרק הבא!", "עולם הקטנטנים", duration, ass_path)
        cast_slots = [
            ("hero", int(VIDEO_WIDTH * 0.50), False, "wave"),
        ]

    rigs = {
        sp: ArticulatedCharacterRig(CHARACTER_PALETTES[sp], base_height=310 if kind == "intro" else 340)
        for sp, _, _, _ in cast_slots
    }
    shadow_base = Image.new("RGBA", (200, 48), (0, 0, 0, 0))
    ImageDraw.Draw(shadow_base).ellipse((20, 10, 180, 38), fill=(22, 34, 52, 85))
    shadow_base = shadow_base.filter(ImageFilter.GaussianBlur(radius=8))

    particles = [
        (((k * 167 + 90) % (VIDEO_WIDTH - 80)) + 40, ((k * 97 + 50) % 420) + 40, 3 + (k % 3), 0.8 + (k % 4) * 0.2, k * 0.7)
        for k in range(10)
    ]

    escaped_ass = _escape_ffmpeg_filter_path(ass_path)
    vf = (
        f"ass='{escaped_ass}',"
        "fade=t=in:st=0:d=0.28,"
        f"fade=t=out:st={duration - 0.30:.2f}:d=0.30,"
        "format=yuv420p"
    )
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
        str(jingle_path),
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-vf",
        vf,
        "-t",
        f"{duration:.3f}",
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

    with tempfile.TemporaryFile(mode="w+b") as stderr_file:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=stderr_file)
        assert proc.stdin is not None
        try:
            for f_idx in range(total_frames):
                t = f_idx / render_fps
                frame = backdrop.copy()

                # Drifting fluffy pastel clouds
                cloud_layer = Image.new("RGBA", (VIDEO_WIDTH, VIDEO_HEIGHT), (0, 0, 0, 0))
                cd = ImageDraw.Draw(cloud_layer)
                c_alpha = 225 if kind == "intro" else 135
                for cx0, cy0, spd in ((140, 110, 16), (620, 80, 11), (1020, 140, 14)):
                    cx = int((cx0 + t * spd) % (VIDEO_WIDTH + 220)) - 110
                    cd.ellipse((cx - 80, cy0 - 28, cx + 80, cy0 + 28), fill=(255, 252, 246, c_alpha))
                    cd.ellipse((cx - 45, cy0 - 48, cx + 45, cy0 + 20), fill=(255, 252, 246, c_alpha))
                frame.alpha_composite(cloud_layer)

                ground_y = VIDEO_HEIGHT - 74
                for idx_c, (sp, pos_x, flip_l, act) in enumerate(cast_slots):
                    rig = rigs[sp]
                    pop_in = min(1.0, max(0.0, (t - idx_c * 0.14) / 0.35))
                    slide_y = int(round((1.0 - pop_in) ** 2 * 140))
                    blink = 2 if (f_idx + idx_c * 21) % 68 in (60, 61) else 0
                    pose_img, _jh, sh_pct = compose_character_pose(
                        rig,
                        t=t + idx_c * 0.3,
                        beat_elapsed=t,
                        is_speaking=False,
                        emotion="excited" if kind == "intro" else "happy",
                        action=act,  # type: ignore[arg-type]
                        viseme=0,
                        blink=blink,
                        gaze_dx=0,
                        facing_left=flip_l,
                    )
                    sw = max(1, int(round(shadow_base.width * rig.scale * (sh_pct / 100.0))))
                    sh = max(1, int(round(shadow_base.height * rig.scale * (sh_pct / 100.0))))
                    frame.alpha_composite(shadow_base.resize((sw, sh), Image.Resampling.BILINEAR), (pos_x - sw // 2, ground_y - sh // 2))
                    frame.alpha_composite(pose_img, (pos_x - pose_img.width // 2, ground_y - int(round(pose_img.height * 0.92)) + slide_y))

                _apply_atmosphere_overlay(frame, t=t, setting_time="morning" if kind == "intro" else "sunset", particles=particles)
                proc.stdin.write(frame.convert("RGB").tobytes())

            proc.stdin.close()
            ret = proc.wait()
            stderr_file.seek(0)
            stderr_out = stderr_file.read().decode("utf-8", errors="replace")
            if ret != 0:
                raise RuntimeError(f"שגיאת FFmpeg ברינדור פתיח/סגיר ({kind}): {stderr_out[-500:]}")
        finally:
            if proc.stdin and not proc.stdin.closed:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
            ass_path.unlink(missing_ok=True)

    return output_path


def generate_episode_thumbnail(
    *,
    background_image_path: Path,
    episode_title: str,
    output_path: Path,
    ffmpeg_bin: str,
    co_star: SpeakerId = "dad",
) -> Path:
    """Generate a high-CTR 1280x720 branded Hebrew YouTube Thumbnail for a cartoon_tv episode."""
    with Image.open(background_image_path) as raw_bg:
        bg = raw_bg.convert("RGBA").resize((VIDEO_WIDTH, VIDEO_HEIGHT), Image.Resampling.LANCZOS)

    # Smooth top-down gradient banner so the Hebrew title pops cleanly with zero hard seam
    glow = Image.new("RGBA", (VIDEO_WIDTH, VIDEO_HEIGHT), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    for gy in range(230):
        alpha = int(round(92 * (1.0 - gy / 230.0) ** 1.4))
        gd.line([(0, gy), (VIDEO_WIDTH, gy)], fill=(18, 30, 54, alpha))
    bg.alpha_composite(glow)

    # Big expressive hero + co-star posing happily for the thumbnail
    partner = co_star if co_star in CHARACTER_PALETTES and co_star != "hero" else "dad"
    hero_rig = ArticulatedCharacterRig(CHARACTER_PALETTES["hero"], base_height=465)
    partner_rig = ArticulatedCharacterRig(CHARACTER_PALETTES[partner], base_height=450)

    hero_pose, _, _ = compose_character_pose(
        hero_rig,
        t=0.6,
        beat_elapsed=0.4,
        is_speaking=True,
        emotion="excited",
        action="jump",
        viseme=4,
        blink=0,
        gaze_dx=0,
        facing_left=False,
    )
    partner_pose, _, _ = compose_character_pose(
        partner_rig,
        t=0.4,
        beat_elapsed=0.4,
        is_speaking=False,
        emotion="happy",
        action="wave",
        viseme=0,
        blink=0,
        gaze_dx=6,
        facing_left=False,
    )

    bg.alpha_composite(partner_pose, (int(VIDEO_WIDTH * 0.23) - partner_pose.width // 2, VIDEO_HEIGHT - int(partner_pose.height * 0.90)))
    bg.alpha_composite(hero_pose, (int(VIDEO_WIDTH * 0.74) - hero_pose.width // 2, VIDEO_HEIGHT - int(hero_pose.height * 0.92)))

    _draw_emotion_badge(bg, anchor_x=int(VIDEO_WIDTH * 0.74), anchor_y=210, t=0.5, emotion="excited")
    _draw_animated_prop(bg, "butterfly", t=0.4, scene_number=1)

    raw_png = output_path.with_suffix(".raw.png")
    ass_path = output_path.with_suffix(".thumb.ass")
    bg.convert("RGB").save(raw_png, format="PNG")

    # Crisp native RTL Hebrew title via FFmpeg libass at t=0.00 (no fade delay on still frame)
    short_title = (episode_title or "עולם הקטנטנים").strip()
    if len(short_title) > 36:
        short_title = short_title[:35].rsplit(" ", 1)[0]
    safe_head = short_title.replace("\n", " ").replace("{", "").replace("}", "").strip()
    thumb_ass = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {VIDEO_WIDTH}\n"
        f"PlayResY: {VIDEO_HEIGHT}\n"
        "WrapStyle: 0\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: ThumbTitle,Noto Sans Hebrew,66,&H00FFFFFF,&H000000FF,&H00482A14,&H80141C2E,"
        "1,0,0,0,100,100,0,0,1,6,3,8,48,48,38,177\n"
        "Style: ThumbBadge,Noto Sans Hebrew,34,&H00FFE98A,&H000000FF,&H90182438,&HB0182438,"
        "1,0,0,0,100,100,0,0,3,10,0,8,48,48,124,177\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        f"Dialogue: 0,0:00:00.00,0:00:05.00,ThumbTitle,,0,0,0,,\u200f{safe_head}\u200f\n"
        "Dialogue: 0,0:00:00.00,0:00:05.00,ThumbBadge,,0,0,0,,\u200fעולם הקטנטנים\u200f\n"
    )
    ass_path.write_text(thumb_ass, encoding="utf-8")

    escaped_ass = _escape_ffmpeg_filter_path(ass_path)
    cmd = [
        ffmpeg_bin,
        "-y",
        "-loglevel",
        "error",
        "-i",
        str(raw_png),
        "-vf",
        f"ass='{escaped_ass}'",
        "-frames:v",
        "1",
        "-q:v",
        "2",
        str(output_path),
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            # Fallback to raw composited thumbnail without text if libass fails
            bg.convert("RGB").save(output_path, format="JPEG", quality=92)
    finally:
        raw_png.unlink(missing_ok=True)
        ass_path.unlink(missing_ok=True)

    return output_path


