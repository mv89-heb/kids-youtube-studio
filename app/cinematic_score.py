"""Original, deterministic music for the 45-second cinematic preview."""

from array import array
from pathlib import Path
import json
import math
import re
import subprocess
import sys
import tempfile
import wave

SCORE_SECONDS = 45.0
SCORE_CUES = (
    (0.0, "פתיחה שקטה עם צלילי פעמון ופד רך"),
    (4.5, "פעימה עדינה בכניסה למסך המחשב"),
    (8.0, "המלודיה מתרחבת כשהעולם נחשף"),
    (12.0, "צליל טיפת מים קצר"),
    (21.0, "תנועה זורמת של פריטות עדינות"),
    (27.0, "שיא הרמוני וצלילי נצנוץ עם הגביש"),
    (35.0, "המלודיה נרגעת לקראת היציאה"),
    (39.0, "פעימה עדינה ביציאה אל הטלפון"),
    (42.0, "סיום רך ודעיכה עד 45 שניות"),
)

# Four beats per bar at 80 BPM. Notes are MIDI pitches.
_CHORDS = (
    (50, 57, 62, 66), (47, 54, 59, 62), (43, 55, 59, 66), (45, 52, 57, 62),
    (50, 57, 62, 66), (47, 54, 59, 66), (43, 55, 59, 62), (45, 52, 57, 61),
    (50, 57, 62, 66), (43, 55, 59, 66), (47, 54, 59, 62), (45, 52, 57, 64),
    (43, 55, 59, 62), (50, 57, 62, 66), (50, 57, 62, 69),
)
_MELODY = (
    ((0.5, 74), (1.5, 78), (3.0, 76)),
    ((0.0, 74), (1.5, 71), (2.5, 73)),
    ((0.0, 74), (1.0, 78), (2.5, 76)),
    ((0.0, 73), (1.5, 69), (3.0, 73)),
    ((0.0, 78), (1.0, 76), (2.0, 74), (3.0, 78)),
    ((0.0, 81), (1.5, 78), (2.5, 74)),
    ((0.0, 76), (1.0, 74), (2.0, 71), (3.0, 74)),
    ((0.0, 73), (1.5, 76), (2.5, 73)),
    ((0.0, 78), (0.75, 81), (1.5, 78), (2.5, 76), (3.25, 74)),
    ((0.0, 79), (0.75, 78), (1.5, 76), (2.5, 74), (3.25, 71)),
    ((0.0, 74), (1.0, 78), (2.0, 81), (3.0, 78)),
    ((0.0, 76), (1.0, 73), (2.0, 69), (3.0, 73)),
    ((0.0, 74), (1.5, 71), (2.5, 74)),
    ((0.0, 78), (1.5, 76), (2.5, 74)),
    ((0.0, 74), (1.0, 69), (2.0, 74)),
)


def _frequency(note: int) -> float:
    return 440.0 * 2 ** ((note - 69) / 12)


def _energy(t: float) -> float:
    return (0.58 + 0.20 * math.sin(math.pi * min(1.0, t / 45.0))
            + 0.23 * math.exp(-((t - 28.0) / 4.2) ** 2))


def synthesize_cinematic_score(output_path: Path, sr: int = 44100) -> Path:
    """Write a stereo PCM score with no samples, speech or external assets."""
    if sr < 22050:
        raise ValueError("Sample rate must be at least 22050 Hz.")
    total = round(SCORE_SECONDS * sr)
    left, right = array("f", [0.0]) * total, array("f", [0.0]) * total

    def add(start: float, duration: float, note: int, amp: float, pan: float, kind: str):
        offset = round(start * sr)
        size = min(round(duration * sr), total - offset)
        if size <= 0:
            return
        f = _frequency(note)
        lg, rg = math.sqrt((1 - pan) / 2), math.sqrt((1 + pan) / 2)
        for i in range(size):
            t = i / sr
            if kind == "pad":
                env = min(1.0, t / 0.68, (duration - t) / 0.82)
                env = max(0.0, env) ** 1.3
                value = (math.sin(2 * math.pi * f * t)
                         + 0.23 * math.sin(2 * math.pi * f * 1.002 * t)
                         + 0.10 * math.sin(2 * math.pi * f * 2.003 * t))
            else:
                attack = min(1.0, t / (0.008 if kind == "bell" else 0.018))
                release = min(1.0, max(0.0, (duration - t) / 0.10))
                env = attack * release * math.exp(-t * (3.1 if kind == "bell" else 2.5))
                phase = 2 * math.pi * f * t
                value = math.sin(phase) + 0.25 * math.sin(phase * 2.01) * math.exp(-t * 2)
                if kind == "bell":
                    value += 0.17 * math.sin(phase * 3.98) * math.exp(-t * 4)
            sample = amp * env * value
            left[offset + i] += sample * lg
            right[offset + i] += sample * rg

    for bar, chord in enumerate(_CHORDS):
        start = bar * 3.0
        strength = _energy(start)
        for k, note in enumerate(chord):
            add(start, 3.0, note, 0.018 * strength, -0.55 + k * 0.36, "pad")
        for beat in (0.0, 2.0):
            add(start + beat * 0.75, 1.25, chord[0], 0.060 * strength, -0.16, "pluck")
        for beat, note in _MELODY[bar]:
            add(start + beat * 0.75, 1.12, note, 0.083 * strength, 0.15, "bell")
        if 7 <= bar <= 11:
            for k in range(4):
                add(start + 0.375 + k * 0.75, 0.55, chord[1 + k % 3] + 12,
                    0.022 * strength, (-1) ** k * 0.62, "pluck")

    # Screen dives and the crystal reveal have their own synchronized accents.
    for at, notes in ((4.5, (50, 62)), (12.0, (81,)), (27.0, (74, 78, 81, 86)),
                      (39.0, (45, 57))):
        for k, note in enumerate(notes):
            add(at + k * 0.085, 0.9, note, 0.045 if at != 27 else 0.038,
                (k - 1) * 0.22, "bell")

    # Short stereo reflections soften the synthesized instruments.
    dry_l, dry_r = array("f", left), array("f", right)
    for delay, gain in ((0.085, 0.10), (0.17, 0.065), (0.31, 0.035)):
        lag = round(delay * sr)
        for i in range(lag, total):
            left[i] += dry_r[i - lag] * gain
            right[i] += dry_l[i - lag] * gain
    fade = round(1.25 * sr)
    peak = 0.0
    for i in range(total):
        g = min(1.0, i / (sr * 0.15), (total - 1 - i) / fade)
        left[i] *= g
        right[i] *= g
        peak = max(peak, abs(left[i]), abs(right[i]))
    gain = 0.72 / max(peak, 1e-9)
    pcm = array("h")
    for l, r in zip(left, right):
        pcm.extend((round(l * gain * 32767), round(r * gain * 32767)))
    if sys.byteorder != "little":
        pcm.byteswap()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(output_path), "wb") as out:
        out.setparams((2, 2, sr, total, "NONE", "not compressed"))
        out.writeframes(pcm.tobytes())
    return output_path


def render_cinematic_score(output_path: Path, ffmpeg_bin: str = "ffmpeg") -> Path:
    """Normalize the original score for a quiet social-video mix."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        raw = synthesize_cinematic_score(Path(tmp) / "raw.wav")
        base = "loudnorm=I=-18:TP=-1.5:LRA=7"
        check = subprocess.run(
            [ffmpeg_bin, "-hide_banner", "-i", str(raw), "-af", base + ":print_format=json",
             "-f", "null", "-"], capture_output=True, text=True, check=True,
        )
        match = re.search(r"\{\s*\"input_i\".*?\}", check.stderr, re.S)
        if not match:
            raise RuntimeError("FFmpeg did not report loudness measurements.")
        m = json.loads(match.group())
        norm = (base + f":measured_I={m['input_i']}:measured_TP={m['input_tp']}"
                f":measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}"
                f":offset={m['target_offset']}:linear=true")
        subprocess.run(
            [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error", "-i", str(raw),
             "-af", norm, "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", str(output_path)],
            check=True,
        )
    return output_path
