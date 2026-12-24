"""Free local episode production: prepared script + Piper + PIL/FFmpeg.

No Gemini, no paid APIs, no quota evidence. The approved character master is
varied per scene (shot scale, flip, time-of-day grade) with camera moves,
parallax foreground, painted b-roll cutaways, drifting particles, Hebrew subtitles, crossfade
transitions, title/end cards and an original synthesized music pad.
"""

from __future__ import annotations

import logging
import math
import os
import re
import random
import shutil
import subprocess
import wave
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_STORYBOARD_PATH = PROJECT_ROOT / "assets" / "episodes" / "moonlit_meadow_18_scene.json"
MASTER_CHARACTER_PATH = PROJECT_ROOT / "assets" / "world_kids_character_master.jpg"
FPS = 24
CROSSFADE_SECONDS = 0.6
PIPER_ATTRIBUTION = (
    "קריינות בעברית: קול Noa מאת thewh1teagle (CC BY 4.0). "
    "מקור: https://huggingface.co/thewh1teagle/piper-he-noa"
)

_FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/noto/NotoSansHebrew-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSansHebrew-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)


def _font(size: int) -> ImageFont.FreeTypeFont:
    for candidate in _FONT_CANDIDATES:
        if Path(candidate).is_file():
            return ImageFont.truetype(candidate, size)
    return ImageFont.load_default()


# ---------------------------------------------------------------- visual plan

_PALETTES = {
    "morning": dict(sky_top=(120, 190, 235), sky_bottom=(255, 240, 200), far=(120, 180, 130),
                    near=(80, 155, 95), ground=(62, 135, 78), accent=(255, 214, 110), orb=(255, 236, 170)),
    "day": dict(sky_top=(85, 165, 230), sky_bottom=(210, 240, 250), far=(105, 175, 125),
                near=(70, 150, 90), ground=(55, 130, 72), accent=(255, 225, 130), orb=(255, 244, 190)),
    "sunset": dict(sky_top=(86, 70, 150), sky_bottom=(250, 160, 105), far=(95, 115, 95),
                   near=(60, 100, 72), ground=(45, 85, 58), accent=(255, 190, 120), orb=(255, 205, 140)),
    "night": dict(sky_top=(14, 24, 64), sky_bottom=(52, 74, 118), far=(45, 78, 80),
                  near=(32, 64, 62), ground=(24, 54, 48), accent=(255, 228, 150), orb=(240, 240, 220)),
}
_SETTINGS = ("meadow", "forest", "pond", "hill", "flowers", "path")
_CAMERA_MOVES = ("zoom_in", "pan_right", "zoom_out", "pan_left", "tilt_up", "zoom_in")
_SHOTS = ("wide", "medium", "close", "medium", "wide", "close")


@dataclass(frozen=True)
class SceneVisualPlan:
    scene_number: int
    setting: str
    setting_time: str
    camera_move: str
    shot: str
    character_side: str  # left | center | right
    particles: str  # fireflies | petals | leaves | stars
    palette: dict


def scene_visual_plan(scene) -> SceneVisualPlan:
    """Deterministic, varied visual plan so consecutive scenes never look identical."""
    n = int(getattr(scene, "scene_number", 1) or 1)
    prompt = (getattr(scene, "image_prompt_en", "") or "").lower()
    setting_time = getattr(scene, "setting_time", "day") or "day"
    if setting_time not in _PALETTES:
        setting_time = "day"
    if re.search(r"\b(pond|lake|river|stream)\b", prompt):
        setting = "pond"
    elif "forest" in prompt or "tree" in prompt:
        setting = "forest"
    elif "flower" in prompt:
        setting = "flowers"
    elif "hill" in prompt:
        setting = "hill"
    elif "path" in prompt or "trail" in prompt:
        setting = "path"
    else:
        setting = _SETTINGS[(n - 1) % len(_SETTINGS)]
    particles = (
        "fireflies" if setting_time == "night"
        else "petals" if setting in ("flowers", "meadow")
        else "leaves" if setting == "forest"
        else "petals"
    )
    return SceneVisualPlan(
        scene_number=n,
        setting=setting,
        setting_time=setting_time,
        camera_move=_CAMERA_MOVES[(n - 1) % len(_CAMERA_MOVES)],
        shot=_SHOTS[(n - 1) % len(_SHOTS)],
        character_side=("center", "right", "left", "center", "left", "right")[(n - 1) % 6],
        particles=particles,
        palette=_PALETTES[setting_time],
    )


# ------------------------------------------------------------- photo scene base

def photo_scene_base(plan: SceneVisualPlan, width: int, height: int,
                     master_path: Path = MASTER_CHARACTER_PATH) -> Image.Image:
    """Varied photographic base from the approved master: shot scale, flip and
    time-of-day grade differ per scene so the hero never looks frozen-identical."""
    if not master_path.is_file():
        raise FileNotFoundError(f"תמונת הדמות המאושרת חסרה: {master_path}")
    image = Image.open(master_path).convert("RGB")
    if plan.scene_number % 2 == 0:
        image = image.transpose(Image.FLIP_LEFT_RIGHT)
    w, h = image.size
    zoom = {"wide": 1.0, "medium": 1.28, "close": 1.62}[plan.shot]
    crop_w, crop_h = int(w / zoom), int(h / zoom)
    center_x = {"left": 0.58, "center": 0.50, "right": 0.42}[plan.character_side]
    center_y = 0.46 if plan.shot == "close" else 0.50
    left = max(0, min(w - crop_w, int(w * center_x - crop_w / 2)))
    top = max(0, min(h - crop_h, int(h * center_y - crop_h / 2)))
    image = image.crop((left, top, left + crop_w, top + crop_h)).resize((width, height), Image.LANCZOS)
    image = ImageEnhance.Color(image).enhance(1.12)
    image = ImageEnhance.Sharpness(image).enhance(1.15)
    if plan.setting_time == "night":
        image = ImageEnhance.Brightness(image).enhance(0.62)
        tint = Image.new("RGBA", image.size, (26, 40, 96, 96))
        image = Image.alpha_composite(image.convert("RGBA"), tint).convert("RGB")
        draw = ImageDraw.Draw(image, "RGBA")
        rng = random.Random(4000 + plan.scene_number)
        for _ in range(110):
            x, y = rng.randint(0, width), rng.randint(0, int(height * 0.42))
            r = rng.choice((1, 1, 2, 3))
            draw.ellipse((x - r, y - r, x + r, y + r), fill=(248, 246, 220, rng.randint(130, 255)))
        moon_x = int(width * (0.16 if plan.scene_number % 2 else 0.84))
        moon_y, moon_r = int(height * 0.17), int(height * 0.07)
        for glow_r, alpha in ((moon_r * 3, 30), (moon_r * 2, 52)):
            draw.ellipse((moon_x - glow_r, moon_y - glow_r, moon_x + glow_r, moon_y + glow_r),
                         fill=(240, 240, 220, alpha))
        draw.ellipse((moon_x - moon_r, moon_y - moon_r, moon_x + moon_r, moon_y + moon_r), fill=(242, 242, 224))
        draw.ellipse((moon_x - moon_r // 3, moon_y - moon_r, moon_x + moon_r, moon_y + moon_r),
                     fill=(30, 44, 92, 235))
    elif plan.setting_time == "sunset":
        tint = Image.new("RGBA", image.size, (255, 138, 72, 52))
        image = Image.alpha_composite(image.convert("RGBA"), tint).convert("RGB")
        glow = Image.new("RGBA", image.size, (0, 0, 0, 0))
        gd = ImageDraw.Draw(glow)
        gx = int(width * (0.2 if plan.scene_number % 2 else 0.8))
        for r, alpha in ((int(height * .55), 34), (int(height * .36), 52), (int(height * .2), 74)):
            gd.ellipse((gx - r, int(height * .3) - r, gx + r, int(height * .3) + r), fill=(255, 196, 120, alpha))
        image = Image.alpha_composite(image.convert("RGBA"), glow.filter(ImageFilter.GaussianBlur(40))).convert("RGB")
    elif plan.setting_time == "morning":
        image = ImageEnhance.Brightness(image).enhance(1.08)
    return image


# ---------------------------------------------------------------- backgrounds

def _lerp(a: tuple, b: tuple, t: float) -> tuple:
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _hill(draw: ImageDraw.ImageDraw, w: int, base_y: int, amp: int, color: tuple, rng: random.Random, phase: float) -> None:
    points = []
    for x in range(0, w + 40, 40):
        y = base_y + int(math.sin(x / w * math.pi * 2 + phase) * amp + rng.randint(-6, 6))
        points.append((x, y))
    draw.polygon(points + [(w, draw._image.height), (0, draw._image.height)], fill=color)


def _tree(draw: ImageDraw.ImageDraw, x: int, base_y: int, scale: float, night: bool, rng: random.Random) -> None:
    trunk = (52, 42, 38) if night else (105, 76, 52)
    canopy = (24, 56, 54) if night else (46, 110, 66)
    canopy_hi = (34, 74, 68) if night else (74, 140, 84)
    trunk_h = int(110 * scale)
    draw.rectangle((x - 8 * scale, base_y - trunk_h, x + 8 * scale, base_y), fill=trunk)
    for dx, dy, r in ((0, -trunk_h - 30, 62), (-46, -trunk_h + 6, 44), (46, -trunk_h + 2, 47), (0, -trunk_h + 26, 50)):
        cx, cy, rr = int(x + dx * scale), int(base_y + dy * scale), int(r * scale)
        draw.ellipse((cx - rr, cy - rr, cx + rr, cy + rr), fill=canopy)
        draw.ellipse((cx - rr, cy - rr, cx + rr // 3, cy + rr // 3), fill=canopy_hi)


def paint_background(plan: SceneVisualPlan, width: int, height: int) -> Image.Image:
    """Paint a rich, layered storybook background for one scene."""
    rng = random.Random(7000 + plan.scene_number * 131)
    pal = plan.palette
    night = plan.setting_time == "night"
    img = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(img, "RGBA")
    for y in range(height):
        draw.line((0, y, width, y), fill=_lerp(pal["sky_top"], pal["sky_bottom"], y / height))
    if night:
        for _ in range(140):
            x, y = rng.randint(0, width), rng.randint(0, int(height * 0.55))
            r = rng.choice((1, 1, 2, 2, 3))
            draw.ellipse((x - r, y - r, x + r, y + r), fill=(245, 242, 214, rng.randint(120, 255)))
    # Sun / moon with glow, position varies per scene.
    orb_x = int(width * (0.18 + 0.16 * ((plan.scene_number * 2) % 5)))
    orb_y = int(height * (0.30 if plan.setting_time == "sunset" else 0.20))
    orb_r = int(height * (0.075 if night else 0.09))
    for glow_r, alpha in ((orb_r * 3, 26), (orb_r * 2, 44), (int(orb_r * 1.35), 70)):
        draw.ellipse((orb_x - glow_r, orb_y - glow_r, orb_x + glow_r, orb_y + glow_r),
                     fill=pal["orb"] + (alpha,))
    draw.ellipse((orb_x - orb_r, orb_y - orb_r, orb_x + orb_r, orb_y + orb_r), fill=pal["orb"])
    if night:  # crescent shadow
        draw.ellipse((orb_x - orb_r // 3, orb_y - orb_r, orb_x + orb_r, orb_y + orb_r),
                     fill=pal["sky_top"] + (235,))
    # Clouds
    cloud = (235, 240, 250, 90) if not night else (120, 135, 175, 70)
    for _ in range(5):
        cx, cy, s = rng.randint(0, width), rng.randint(int(height * .06), int(height * .34)), rng.uniform(.7, 1.5)
        for dx, dy, r in ((0, 0, 46), (-52, 10, 34), (54, 8, 38), (0, -22, 36)):
            draw.ellipse((cx + (dx - r) * s, cy + (dy - r * .55) * s, cx + (dx + r) * s, cy + (dy + r * .55) * s), fill=cloud)
    _hill(draw, width, int(height * 0.52), int(height * 0.045), pal["far"], rng, plan.scene_number)
    if plan.setting == "forest":
        for x in range(-40, width + 60, 130):
            _tree(draw, x + rng.randint(-25, 25), int(height * 0.66), rng.uniform(.9, 1.4), night, rng)
    _hill(draw, width, int(height * 0.66), int(height * 0.04), pal["near"], rng, plan.scene_number * 2.1)
    draw.rectangle((0, int(height * 0.78), width, height), fill=pal["ground"])
    _hill(draw, width, int(height * 0.80), int(height * 0.025), pal["ground"], rng, plan.scene_number * 3.7)
    if plan.setting == "pond":
        pond = (70, 130, 180) if not night else (40, 80, 130)
        draw.ellipse((width * .08, height * .80, width * .92, height * 1.02), fill=pond)
        for _ in range(26):
            x, y = rng.randint(int(width * .15), int(width * .85)), rng.randint(int(height * .84), int(height * .96))
            draw.line((x, y, x + rng.randint(18, 60), y), fill=(200, 230, 250, 120), width=3)
        draw.ellipse((orb_x - 26, height * .845, orb_x + 26, height * .885), fill=pal["orb"] + (110,))
    if plan.setting == "path":
        path_color = (196, 164, 116) if not night else (110, 100, 84)
        draw.polygon([(width * .40, height), (width * .60, height), (width * .525, height * .72),
                      (width * .475, height * .72)], fill=path_color)
    # Side trees frame the shot (varied count/side).
    if plan.setting != "forest":
        _tree(draw, int(width * 0.06), int(height * 0.84), 1.25, night, rng)
        if plan.scene_number % 2:
            _tree(draw, int(width * 0.95), int(height * 0.82), 1.05, night, rng)
    # Flowers + grass detail
    flower_colors = [(245, 150, 180), (255, 220, 130), (200, 170, 250), (255, 255, 255)]
    count = 90 if plan.setting == "flowers" else 36
    for _ in range(count):
        x, y = rng.randint(10, width - 10), rng.randint(int(height * .80), height - 8)
        c = rng.choice(flower_colors)
        r = rng.randint(3, 6)
        for dx, dy in ((-r, 0), (r, 0), (0, -r), (0, r)):
            draw.ellipse((x + dx - r // 2, y + dy - r // 2, x + dx + r // 2, y + dy + r // 2), fill=c)
        draw.ellipse((x - 2, y - 2, x + 2, y + 2), fill=(250, 200, 80))
    grass = _lerp(pal["ground"], (255, 255, 255), 0.18)
    for _ in range(260):
        x, y = rng.randint(0, width), rng.randint(int(height * .80), height)
        draw.line((x, y, x + rng.randint(-6, 6), y - rng.randint(8, 26)), fill=grass, width=2)
    return img.filter(ImageFilter.GaussianBlur(0.6))


# ------------------------------------------------------------------- subtitles

def _wrap_hebrew(text: str, font: ImageFont.FreeTypeFont, max_width: int) -> list[str]:
    words, lines, current = text.split(), [], ""
    probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    for word in words:
        trial = f"{current} {word}".strip()
        if probe.textlength(trial, font=font) <= max_width or not current:
            current = trial
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines[:3]


def _draw_subtitles(frame: Image.Image, narration: str, progress: float) -> None:
    w, h = frame.size
    font = _font(max(26, int(h * 0.042)))
    lines = _wrap_hebrew(narration.replace(".", "").replace(",", ""), font, int(w * 0.82))
    if not lines:
        return
    line_h = int(font.size * 1.35)
    box_h = line_h * len(lines) + 36
    box = Image.new("RGBA", (int(w * 0.90), box_h), (18, 26, 44, 168))
    frame.alpha_composite(box, (int(w * 0.05), h - box_h - int(h * 0.045)))
    draw = ImageDraw.Draw(frame)
    words_total = max(1, len(narration.split()))
    spoken = int(words_total * min(1.0, progress))
    seen = 0
    y = h - box_h - int(h * 0.045) + 18
    for line in lines:
        line_words = len(line.split())
        color = (255, 226, 150) if seen < spoken else (255, 250, 240)
        draw.text((w // 2, y), line, font=font, fill=color, anchor="ma",
                  stroke_width=2, stroke_fill=(10, 16, 30))
        seen += line_words
        y += line_h


# ------------------------------------------------------------------ music pad

def synth_music_pad(path: Path, duration_seconds: float, sample_rate: int = 22050) -> Path:
    """Original gentle chord pad (C–Am–F–G arpeggio), synthesized locally."""
    import numpy as np

    chords = [(261.63, 329.63, 392.00), (220.00, 261.63, 329.63),
              (174.61, 220.00, 261.63), (196.00, 246.94, 293.66)]
    total = int(duration_seconds * sample_rate)
    audio = np.zeros(total, dtype=np.float64)
    chord_len = 4.0
    t_all = np.arange(total) / sample_rate
    for start in np.arange(0, duration_seconds, chord_len):
        chord = chords[int(start // chord_len) % len(chords)]
        for i, freq in enumerate(chord):
            note_start = start + i * 0.9
            idx = (t_all >= note_start) & (t_all < note_start + chord_len)
            t = t_all[idx] - note_start
            env = np.minimum(1.0, t / 0.4) * np.exp(-t / 2.6)
            audio[idx] += 0.10 * env * (np.sin(2 * np.pi * freq * t) + 0.35 * np.sin(4 * np.pi * freq * t))
    fade = int(sample_rate * 1.5)
    if total > fade * 2:
        audio[:fade] *= np.linspace(0, 1, fade)
        audio[-fade:] *= np.linspace(1, 0, fade)
    pcm = np.clip(audio, -0.9, 0.9)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes((pcm * 32767).astype("<i2").tobytes())
    return path


# ------------------------------------------------------------------- rendering

def _ease(t: float) -> float:
    return t * t * (3 - 2 * t)


def render_scene_frame(
    background: Image.Image,
    plan: SceneVisualPlan,
    narration: str,
    t: float,
    duration: float,
    size: tuple[int, int],
    show_subtitles: bool = True,
) -> Image.Image:
    """One animated frame: camera move, gentle bob, parallax foreground,
    drifting particles, vignette and Hebrew subtitles."""
    w, h = size
    progress = min(1.0, t / max(duration, 0.01))
    eased = _ease(progress)
    bw, bh = background.size
    zoom = {"zoom_in": 1.0 + 0.10 * eased, "zoom_out": 1.10 - 0.10 * eased}.get(plan.camera_move, 1.06)
    crop_w, crop_h = int(bw / zoom), int(bh / zoom)
    max_x, max_y = bw - crop_w, bh - crop_h
    if plan.camera_move == "pan_right":
        cx = int(max_x * eased)
    elif plan.camera_move == "pan_left":
        cx = int(max_x * (1 - eased))
    else:
        cx = max_x // 2
    cy = int(max_y * (1 - eased)) if plan.camera_move == "tilt_up" else max_y // 2
    cy = max(0, min(max_y, cy + int(math.sin(t * 2.6) * 3)))  # breathing bob
    frame = background.crop((cx, cy, cx + crop_w, cy + crop_h)).resize(size, Image.BILINEAR).convert("RGBA")

    # Parallax foreground: swaying grass/flowers along the bottom edge.
    fg = Image.new("RGBA", size, (0, 0, 0, 0))
    fd = ImageDraw.Draw(fg)
    rng = random.Random(5200 + plan.scene_number)
    sway = math.sin(t * 1.9) * 6
    night = plan.setting_time == "night"
    blade = (16, 42, 34, 215) if night else (34, 92, 48, 205)
    for _ in range(150):
        x = rng.randint(-10, w + 10)
        blade_h = rng.randint(int(h * .05), int(h * .16))
        fd.line((x, h, x + sway + rng.randint(-8, 8), h - blade_h), fill=blade, width=4)
    for _ in range(22):
        x, y = rng.randint(0, w), h - rng.randint(4, int(h * .07))
        c = rng.choice([(245, 150, 180, 220), (255, 220, 130, 220), (255, 255, 255, 220)])
        r = rng.randint(4, 8)
        fd.ellipse((x - r, y - r, x + r, y + r), fill=c)
    frame.alpha_composite(fg.filter(ImageFilter.GaussianBlur(1.2)))

    # Drifting particles (fireflies / petals / leaves).
    rng = random.Random(9100 + plan.scene_number)
    overlay = Image.new("RGBA", size, (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    for i in range(26):
        seed_x, seed_y = rng.random(), rng.random()
        speed = 0.012 + rng.random() * 0.02
        x = int(((seed_x + t * speed) % 1.0) * w + math.sin(t * 1.3 + i) * 14)
        y = int(((seed_y + t * speed * 0.55) % 1.0) * h * 0.9)
        if plan.particles == "fireflies":
            glow = 90 + int(70 * (0.5 + 0.5 * math.sin(t * 2.4 + i * 1.7)))
            od.ellipse((x - 7, y - 7, x + 7, y + 7), fill=(255, 226, 140, glow // 3))
            od.ellipse((x - 2, y - 2, x + 2, y + 2), fill=(255, 236, 170, glow))
        elif plan.particles == "leaves":
            od.ellipse((x - 6, y - 3, x + 6, y + 3), fill=(110, 180, 100, 150))
        else:
            od.ellipse((x - 5, y - 3, x + 5, y + 3), fill=(255, 205, 225, 150))
    frame.alpha_composite(overlay)
    vignette = Image.new("L", size, 0)
    ImageDraw.Draw(vignette).ellipse((-w * 0.25, -h * 0.25, w * 1.25, h * 1.25), fill=255)
    vignette = vignette.filter(ImageFilter.GaussianBlur(90))
    dark = Image.new("RGBA", size, (8, 12, 26, 70))
    frame.paste(dark, (0, 0), Image.eval(vignette, lambda v: 255 - v))
    if show_subtitles:
        _draw_subtitles(frame, narration, progress)
    return frame.convert("RGB")


def scene_base_image(plan: SceneVisualPlan, scene, width: int, height: int) -> Image.Image:
    """Photographic hero scenes; painted varied backgrounds for b-roll cutaways."""
    if getattr(scene, "visual_role", "") == "environment_broll":
        # Character-free photographic cutaway: crop a side region of the master
        # meadow, then apply the same time-of-day grade via a wide plan clone.
        image = Image.open(MASTER_CHARACTER_PATH).convert("RGB")
        w, h = image.size
        if plan.scene_number % 2:
            image = image.crop((0, 0, int(w * 0.52), h))
        else:
            image = image.crop((int(w * 0.48), 0, w, h))
        image = image.resize((width, height), Image.LANCZOS)
        if plan.setting_time == "night":
            image = ImageEnhance.Brightness(image).enhance(0.6)
            tint = Image.new("RGBA", image.size, (26, 40, 96, 96))
            image = Image.alpha_composite(image.convert("RGBA"), tint).convert("RGB")
        elif plan.setting_time == "sunset":
            tint = Image.new("RGBA", image.size, (255, 138, 72, 52))
            image = Image.alpha_composite(image.convert("RGBA"), tint).convert("RGB")
        return image
    return photo_scene_base(plan, width, height)


def _card_frame(title: str, subtitle: str, size: tuple[int, int], plan: SceneVisualPlan) -> Image.Image:
    bg = photo_scene_base(plan, int(size[0] * 1.1), int(size[1] * 1.1))
    frame = render_scene_frame(bg, plan, "", 1.0, 3.0, size, show_subtitles=False).convert("RGBA")
    w, h = size
    draw = ImageDraw.Draw(frame)
    title_font = _font(max(40, int(h * 0.085)))
    sub_font = _font(max(24, int(h * 0.04)))
    for i, line in enumerate(_wrap_hebrew(title, title_font, int(w * 0.85))):
        draw.text((w // 2, int(h * 0.16) + i * int(title_font.size * 1.3)), line,
                  font=title_font, fill=(255, 250, 235), anchor="ma",
                  stroke_width=3, stroke_fill=(24, 36, 64))
    if subtitle:
        draw.text((w // 2, int(h * 0.86)), subtitle, font=sub_font, fill=(255, 232, 180),
                  anchor="ma", stroke_width=2, stroke_fill=(24, 36, 64))
    return frame.convert("RGB")


def load_prepared_storyboard(path: Path = DEFAULT_STORYBOARD_PATH):
    from app.pipeline import Storyboard

    if not path.is_file():
        raise FileNotFoundError(f"תסריט מוכן לא נמצא: {path}")
    return Storyboard.model_validate_json(path.read_text(encoding="utf-8"))


def run_local_episode(
    job_id: str,
    storyboard_override=None,
    show_subtitles: bool = True,
    progress_callback: Optional[Callable[[int, str, Optional[dict]], None]] = None,
    on_complete_before_cleanup: Optional[Callable[[Path, object], Optional[dict]]] = None,
    width: int = 1280,
    height: int = 720,
) -> dict:
    """Produce a full episode locally for $0. Raises Hebrew errors on failure."""
    from app.pipeline import _generate_piper_he_noa, get_work_dir, probe_media_duration

    def report(pct: int, message: str, extra: Optional[dict] = None) -> None:
        if progress_callback:
            progress_callback(pct, message, extra)

    if shutil.which("ffmpeg") is None:
        raise RuntimeError("FFmpeg חסר בשרת — לא ניתן להפיק סרטון מקומי.")
    if shutil.which("piper") is None:
        raise RuntimeError("קריינות Piper חסרה בשרת (piper-tts לא מותקן). יש לפרוס מחדש עם requirements מעודכן.")

    storyboard = storyboard_override or load_prepared_storyboard()
    scenes = list(storyboard.scenes)
    if len(scenes) < 2:
        raise RuntimeError("התסריט המוכן חייב להכיל לפחות שתי סצנות.")
    work_dir = get_work_dir(job_id)
    work_dir.mkdir(parents=True, exist_ok=True)
    report(5, f"הפקה מקומית חינמית: {storyboard.youtube_title} ({len(scenes)} סצנות)",
           {"youtube_title": storyboard.youtube_title, "total_scenes": len(scenes)})

    # 1) Narration per scene (Piper Noa, local).
    scene_audio: list[tuple[object, Path, float]] = []
    for i, scene in enumerate(scenes):
        audio_path = work_dir / f"scene_{scene.scene_number:03d}.wav"
        duration = _generate_piper_he_noa(scene.narration_he, audio_path)
        scene_audio.append((scene, audio_path, max(2.5, duration + 0.7)))
        report(5 + int(25 * (i + 1) / len(scenes)), f"קריינות סצנה {i + 1}/{len(scenes)} מוכנה",
               {"current_scene": i + 1, "total_scenes": len(scenes)})

    title_seconds, end_seconds = 3.0, 3.5
    total_seconds = title_seconds + sum(d for _, _, d in scene_audio) + end_seconds
    music_path = synth_music_pad(work_dir / "music_pad.wav", total_seconds)

    # 2) Render frames straight into FFmpeg (crossfades via frame blending).
    final_path = work_dir / "final_episode.mp4"
    narration_concat = work_dir / "narration_concat.txt"
    silence = work_dir / "silence.wav"
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=22050:cl=mono",
                    "-t", str(title_seconds), str(silence)],
                   capture_output=True, timeout=60, check=True)
    lines = [f"file '{silence}'"]
    for scene, audio_path, duration in scene_audio:
        padded = work_dir / f"padded_{scene.scene_number:03d}.wav"
        subprocess.run(["ffmpeg", "-y", "-i", str(audio_path), "-af", f"apad=whole_dur={duration}",
                        "-ar", "22050", "-ac", "1", str(padded)],
                       capture_output=True, timeout=120, check=True)
        lines.append(f"file '{padded}'")
    end_silence = work_dir / "end_silence.wav"
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=22050:cl=mono",
                    "-t", str(end_seconds), str(end_silence)],
                   capture_output=True, timeout=60, check=True)
    lines.append(f"file '{end_silence}'")
    narration_concat.write_text("\n".join(lines), encoding="utf-8")

    cmd = [
        "ffmpeg", "-y",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{width}x{height}", "-r", str(FPS), "-i", "-",
        "-f", "concat", "-safe", "0", "-i", str(narration_concat),
        "-i", str(music_path),
        "-filter_complex",
        "[1:a]aresample=44100,volume=1.0[voice];[2:a]aresample=44100,volume=0.55[music];"
        "[voice][music]amix=inputs=2:duration=first:dropout_transition=0,"
        "loudnorm=I=-14:TP=-1.5:LRA=11[aout]",
        "-map", "0:v", "-map", "[aout]",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", "-shortest",
        str(final_path),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    assert proc.stdin is not None
    size = (width, height)
    fade_frames = int(CROSSFADE_SECONDS * FPS)

    def emit(frames) -> None:
        for frame in frames:
            proc.stdin.write(frame.tobytes())

    try:
        first_plan = scene_visual_plan(scenes[0])
        title_frame = _card_frame(storyboard.youtube_title, "עולם הקטנטנים", size, first_plan)
        emit([title_frame] * int(title_seconds * FPS))
        previous_tail: list[Image.Image] = []
        for i, (scene, _audio, duration) in enumerate(scene_audio):
            plan = scene_visual_plan(scene)
            background = scene_base_image(plan, scene, int(width * 1.12), int(height * 1.12))
            total_frames = int(duration * FPS)
            head: list[Image.Image] = []
            for f in range(total_frames):
                frame = render_scene_frame(background, plan, scene.narration_he,
                                           f / FPS, duration, size, show_subtitles)
                if f < fade_frames and previous_tail:
                    alpha = (f + 1) / (fade_frames + 1)
                    frame = Image.blend(previous_tail[f], frame, alpha)
                if f >= total_frames - fade_frames:
                    head.append(frame)
                proc.stdin.write(frame.tobytes())
            previous_tail = head
            report(30 + int(62 * (i + 1) / len(scene_audio)),
                   f"סצנה {i + 1}/{len(scene_audio)} רונדרה ({plan.setting}, {plan.camera_move})",
                   {"current_scene": i + 1, "total_scenes": len(scene_audio)})
        last_plan = scene_visual_plan(scenes[-1])
        end_frame = _card_frame("תודה שצפיתם!", "נתראה בפרק הבא בעולם הקטנטנים", size, last_plan)
        emit([end_frame] * int(end_seconds * FPS))
    finally:
        proc.stdin.close()
    stderr = proc.stderr.read().decode("utf-8", "replace") if proc.stderr else ""
    if proc.wait(timeout=600) != 0 or not final_path.is_file() or final_path.stat().st_size < 50_000:
        raise RuntimeError(f"רינדור FFmpeg נכשל: {stderr[-800:]}")

    # Thumbnail from a mid-episode frame.
    thumb_path = work_dir / "episode_thumbnail.jpg"
    mid = scene_audio[len(scene_audio) // 2][0]
    mid_plan = scene_visual_plan(mid)
    _card_frame(storyboard.youtube_title, "", size, mid_plan).save(thumb_path, quality=90)

    report(96, "הסרטון מוכן להורדה", None)
    result = {
        "youtube_title": storyboard.youtube_title,
        "scene_count": len(scenes),
        "duration_seconds": round(probe_media_duration(final_path), 1),
        "engine": "local_free_piper_ffmpeg",
        "cost_usd": 0,
        "attribution": PIPER_ATTRIBUTION,
        "upload_blocked_reason": None,
    }
    if on_complete_before_cleanup:
        extra = on_complete_before_cleanup(final_path, storyboard) or {}
        result.update(extra)
    report(100, "ההפקה המקומית הסתיימה בהצלחה!", None)
    return result
