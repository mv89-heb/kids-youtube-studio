"""100% original procedural cartoon SFX & multi-beat dialogue audio mixer ($0, copyright-free).

Generates soft, warm, broadcast-safe children's TV sound effects (marimba chimes,
gentle pops, playful boings, wooden footsteps, airy whooshes, sparkles) using pure
Python math + wave, and mixes multi-character Hebrew dialogue beats with exact
frame-accurate timing metadata for the 2D cartoon animation engine.
"""

from __future__ import annotations

import logging
import math
import random
import struct
import subprocess
import wave
from pathlib import Path
from typing import Literal, Sequence

logger = logging.getLogger(__name__)

SFX_SAMPLE_RATE = 44100
SfxKind = Literal["none", "pop", "boing", "chime", "giggle_chime", "whoosh", "footsteps", "sparkle"]


def dialogue_pause(previous_speaker: str, next_speaker: str, emotion: str = "calm") -> float:
    """Allow a listener to react before the next line starts."""
    if emotion in ("sad", "sleepy", "calm"):
        return 0.42 if previous_speaker != next_speaker else 0.30
    return 0.30 if previous_speaker != next_speaker else 0.20


def effect_offset(kind: SfxKind) -> float:
    """Place accents near the gesture's contact or peak."""
    return {"pop": 0.16, "boing": 0.22, "chime": 0.12, "sparkle": 0.14,
            "giggle_chime": 0.10, "whoosh": 0.02, "footsteps": 0.0}.get(kind, 0.0)


def _clamp16(val: float) -> int:
    return max(-32767, min(32767, int(round(val * 32767.0))))


def _write_mono_wav(samples: Sequence[float], output_path: Path, sample_rate: int = SFX_SAMPLE_RATE) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(output_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        packed = bytearray()
        for s in samples:
            packed += struct.pack("<h", _clamp16(s))
        wf.writeframes(bytes(packed))
    return output_path


def _soft_tone(freq: float, duration: float, amp: float = 0.32, sr: int = SFX_SAMPLE_RATE) -> list[float]:
    """Warm marimba/celesta-like plucked note with smooth harmonic decay."""
    n = max(1, int(sr * duration))
    out: list[float] = []
    attack = max(1, int(sr * 0.008))
    for i in range(n):
        t = i / sr
        env = (i / attack) if i < attack else math.exp(-t * (6.5 / max(0.12, duration)))
        # Fundamental + gentle 2nd & 3rd harmonics for warm wooden/bell timbre
        sig = (
            0.72 * math.sin(2.0 * math.pi * freq * t)
            + 0.20 * math.sin(2.0 * math.pi * freq * 2.0 * t) * math.exp(-t * 14.0)
            + 0.08 * math.sin(2.0 * math.pi * freq * 3.0 * t) * math.exp(-t * 22.0)
        )
        out.append(sig * env * amp)
    return out


def synthesize_sfx(kind: SfxKind, output_path: Path, sr: int = SFX_SAMPLE_RATE) -> Path | None:
    """Synthesize a gentle, kids-friendly cartoon SFX WAV file."""
    cleaned = (kind or "none").strip().lower()
    if cleaned == "none":
        return None

    samples: list[float] = []

    if cleaned == "pop":
        dur = 0.16
        n = int(sr * dur)
        phase = 0.0
        for i in range(n):
            t = i / sr
            freq = 320.0 + 460.0 * (t / dur) ** 0.7
            phase += 2.0 * math.pi * freq / sr
            env = math.sin(math.pi * (t / dur)) * math.exp(-t * 12.0)
            samples.append(math.sin(phase) * env * 0.38)

    elif cleaned == "boing":
        dur = 0.34
        n = int(sr * dur)
        phase = 0.0
        for i in range(n):
            t = i / sr
            freq = 210.0 + 240.0 * (1.0 - math.exp(-t * 9.0)) + 26.0 * math.sin(2.0 * math.pi * 16.0 * t)
            phase += 2.0 * math.pi * freq / sr
            env = math.exp(-t * 6.0) * min(1.0, t / 0.012)
            samples.append(math.sin(phase) * env * 0.34)

    elif cleaned == "chime":
        # Warm C5 -> G5 pentatonic chime
        n1 = _soft_tone(523.25, 0.24, amp=0.28, sr=sr)
        n2 = _soft_tone(783.99, 0.36, amp=0.30, sr=sr)
        offset = int(sr * 0.11)
        total = max(len(n1), offset + len(n2))
        samples = [0.0] * total
        for i, v in enumerate(n1):
            samples[i] += v
        for i, v in enumerate(n2):
            samples[offset + i] += v

    elif cleaned == "giggle_chime":
        # Playful ascending E5 -> G5 -> A5 -> C6 xylophone trill
        notes = [659.25, 783.99, 880.0, 1046.5]
        step = int(sr * 0.075)
        total = step * len(notes) + int(sr * 0.26)
        samples = [0.0] * total
        for idx, freq in enumerate(notes):
            tone = _soft_tone(freq, 0.22, amp=0.26, sr=sr)
            start = idx * step
            for i, v in enumerate(tone):
                if start + i < total:
                    samples[start + i] += v

    elif cleaned == "sparkle":
        # Magical gentle C6-E6-G6-B6 shimmer
        notes = [1046.5, 1318.5, 1567.98, 1975.53]
        step = int(sr * 0.065)
        total = step * len(notes) + int(sr * 0.32)
        samples = [0.0] * total
        for idx, freq in enumerate(notes):
            tone = _soft_tone(freq, 0.28, amp=0.20, sr=sr)
            start = idx * step
            for i, v in enumerate(tone):
                if start + i < total:
                    samples[start + i] += v

    elif cleaned == "footsteps":
        # 3 soft wooden pit-pat steps
        step_gap = int(sr * 0.13)
        total = step_gap * 3 + int(sr * 0.12)
        samples = [0.0] * total
        for idx, freq in enumerate((260.0, 310.0, 275.0)):
            tap = _soft_tone(freq, 0.09, amp=0.24, sr=sr)
            start = idx * step_gap
            for i, v in enumerate(tap):
                if start + i < total:
                    samples[start + i] += v

    elif cleaned == "whoosh":
        dur = 0.28
        n = int(sr * dur)
        rng = random.Random(42)
        prev = 0.0
        for i in range(n):
            t = i / sr
            # Soft low-pass filtered noise sweep
            raw = rng.uniform(-1.0, 1.0)
            alpha = 0.08 + 0.18 * math.sin(math.pi * (t / dur))
            prev = prev + alpha * (raw - prev)
            env = math.sin(math.pi * (t / dur)) ** 1.6
            samples.append(prev * env * 0.30)
    else:
        return None

    return _write_mono_wav(samples, output_path, sample_rate=sr)


def build_scene_dialogue_audio(
    beat_audio_paths: Sequence[Path],
    beat_durations: Sequence[float],
    beat_sfx: Sequence[SfxKind],
    output_wav_path: Path,
    work_dir: Path,
    ffmpeg_bin: str,
    inter_beat_gap: float = 0.20,
    tail_padding: float = 0.38,
    beat_speakers: Sequence[str] | None = None,
    beat_emotions: Sequence[str] | None = None,
) -> tuple[Path, list[tuple[float, float]], float]:
    """Combine per-beat dialogue WAVs + procedural SFX into one normalized scene WAV.

    Returns:
        (output_wav_path, beat_intervals, total_duration)
        where beat_intervals is [(start_sec, end_sec), ...] for each dialogue beat.
    """
    if not beat_audio_paths:
        raise ValueError("build_scene_dialogue_audio requires at least one beat audio file.")

    beat_intervals: list[tuple[float, float]] = []
    if len(beat_audio_paths) != len(beat_durations):
        raise ValueError("Each dialogue audio file must have a duration.")
    cursor = 0.12 if beat_speakers else 0.0
    for idx, dur in enumerate(beat_durations):
        start = cursor
        end = start + max(0.25, float(dur))
        beat_intervals.append((start, end))
        gap = inter_beat_gap
        if beat_speakers and idx + 1 < len(beat_speakers):
            emotion = beat_emotions[idx] if beat_emotions and idx < len(beat_emotions) else "calm"
            gap = dialogue_pause(beat_speakers[idx], beat_speakers[idx + 1], emotion)
        cursor = end + (gap if idx < len(beat_durations) - 1 else tail_padding)
    total_duration = cursor

    inputs: list[str] = []
    filter_parts: list[str] = []
    mix_labels: list[str] = []
    input_idx = 0

    for idx, (audio_path, (start_sec, _end_sec)) in enumerate(zip(beat_audio_paths, beat_intervals)):
        delay_ms = int(round(start_sec * 1000))
        inputs.extend(["-i", str(audio_path)])
        label = f"v{idx}"
        filter_parts.append(
            f"[{input_idx}:a]aresample={SFX_SAMPLE_RATE},aformat=channel_layouts=stereo,"
            f"adelay={delay_ms}|{delay_ms}[{label}]"
        )
        mix_labels.append(f"[{label}]")
        input_idx += 1

        sfx_kind = beat_sfx[idx] if idx < len(beat_sfx) else "none"
        if sfx_kind and sfx_kind != "none":
            sfx_path = work_dir / f"sfx_{output_wav_path.stem}_{idx:02d}_{sfx_kind}.wav"
            created_sfx = synthesize_sfx(sfx_kind, sfx_path)
            if created_sfx and created_sfx.is_file():
                sfx_delay_ms = max(0, delay_ms + round(effect_offset(sfx_kind) * 1000))
                inputs.extend(["-i", str(created_sfx)])
                s_label = f"s{idx}"
                filter_parts.append(
                    f"[{input_idx}:a]aresample={SFX_SAMPLE_RATE},aformat=channel_layouts=stereo,"
                    f"volume=0.24,adelay={sfx_delay_ms}|{sfx_delay_ms}[{s_label}]"
                )
                mix_labels.append(f"[{s_label}]")
                input_idx += 1

    # Add a silent floor track of exact total_duration so tail_padding is guaranteed
    inputs.extend(
        [
            "-f",
            "lavfi",
            "-t",
            f"{total_duration:.3f}",
            "-i",
            f"anullsrc=channel_layout=stereo:sample_rate={SFX_SAMPLE_RATE}",
        ]
    )
    floor_label = "[floor]"
    filter_parts.append(f"[{input_idx}:a]aformat=channel_layouts=stereo{floor_label}")
    mix_labels.append(floor_label)

    filter_complex = (
        ";".join(filter_parts)
        + f";{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=longest:normalize=0,"
        f"alimiter=limit=0.95:latency=1[aout]"
    )

    output_wav_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg_bin,
        "-y",
        "-loglevel",
        "error",
        *inputs,
        "-filter_complex",
        filter_complex,
        "-map",
        "[aout]",
        "-t",
        f"{total_duration:.3f}",
        "-c:a",
        "pcm_s16le",
        "-ar",
        str(SFX_SAMPLE_RATE),
        "-ac",
        "2",
        str(output_wav_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if res.returncode != 0:
        raise RuntimeError(f"שגיאת FFmpeg במיקס דיאלוג ואפקטים: {res.stderr[-500:]}")

    return output_wav_path, beat_intervals, total_duration


def synthesize_theme_jingle(
    output_path: Path,
    *,
    kind: Literal["intro", "outro"] = "intro",
    sr: int = SFX_SAMPLE_RATE,
) -> Path:
    """Synthesize a cheerful, warm 3.6s original marimba + celesta TV theme jingle (copyright-free)."""
    duration = 3.6
    total = int(sr * duration)
    samples = [0.0] * total

    if kind == "intro":
        # Playful bouncy C-major pentatonic TV opener (C5-E5-G5-A5-G5-C6)
        melody = [
            (0.10, 523.25, 0.34, 0.28),
            (0.42, 659.25, 0.32, 0.28),
            (0.74, 783.99, 0.36, 0.30),
            (1.12, 880.00, 0.32, 0.28),
            (1.46, 783.99, 0.30, 0.26),
            (1.80, 1046.50, 0.72, 0.32),
            (2.45, 783.99, 0.35, 0.22),
            (2.78, 1046.50, 0.75, 0.28),
        ]
        bass = [
            (0.10, 261.63, 0.90, 0.16),
            (1.10, 220.00, 0.85, 0.15),
            (1.80, 261.63, 1.50, 0.17),
        ]
    else:
        # Warm gentle resolving TV outro (G5-E5-D5-C5 with soft sparkle)
        melody = [
            (0.15, 783.99, 0.45, 0.26),
            (0.62, 659.25, 0.45, 0.26),
            (1.10, 587.33, 0.50, 0.25),
            (1.65, 523.25, 1.25, 0.30),
            (2.20, 783.99, 0.65, 0.18),
            (2.55, 1046.50, 0.90, 0.20),
        ]
        bass = [
            (0.15, 196.00, 1.35, 0.14),
            (1.65, 261.63, 1.75, 0.16),
        ]

    for start_s, freq, dur_s, amp in melody + bass:
        tone = _soft_tone(freq, dur_s, amp=amp, sr=sr)
        offset = int(start_s * sr)
        for i, v in enumerate(tone):
            if offset + i < total:
                samples[offset + i] += v

    # Smooth fade-out on final 0.35s
    fade_n = int(0.35 * sr)
    for i in range(fade_n):
        idx = total - fade_n + i
        if 0 <= idx < total:
            samples[idx] *= 1.0 - (i / max(1, fade_n))

    return _write_mono_wav(samples, output_path, sample_rate=sr)


MusicMood = Literal["playful", "bedtime", "curious"]


def infer_episode_music_mood(title_he: str = "", topic_he: str = "") -> MusicMood:
    """Infer the best original soundtrack mood from the episode's Hebrew title and topic."""
    text = f"{title_he} {topic_he}".lower()
    bedtime_words = ("שינה", "חלומות", "לילה", "הרדמה", "חושך", "כוכבים", "ירח", "להירגע", "רעמים", "גשם", "אמבטי")
    curious_words = ("גילה", "מגלה", "מסע", "צבעים", "טבע", "פרח", "זרע", "למה", "איך", "יער", "פרפר")
    if any(w in text for w in bedtime_words):
        return "bedtime"
    if any(w in text for w in curious_words):
        return "curious"
    return "playful"


def synthesize_cartoon_music_bed(
    output_path: Path,
    *,
    loop_seconds: float = 16.0,
    mood: MusicMood = "playful",
    sr: int = SFX_SAMPLE_RATE,
) -> Path:
    """Synthesize a warm, gentle, loopable 16s original kids TV underscore (100% copyright-free).

    Supports 3 moods:
    - 'playful': lively 120 BPM C-major pentatonic marimba bounce
    - 'bedtime': soothing slow F-major lullaby harp/music-box with warm sustained pad
    - 'curious': whimsical G-major celesta sparkle with gentle pizzicato bass
    """
    total = int(sr * loop_seconds)
    samples = [0.0] * total

    if mood == "bedtime":
        # Soothing slow lullaby (F -> Dm -> Bb -> C, gentle 1.0s harp notes + warm soft sine pad)
        bars = [
            (0.0, 174.61, (349.23, 440.00, 523.25, 440.00)),
            (4.0, 146.83, (293.66, 349.23, 440.00, 349.23)),
            (8.0, 233.08, (349.23, 466.16, 587.33, 466.16)),
            (12.0, 196.00, (329.63, 392.00, 523.25, 392.00)),
        ]
        for bar_start, bass_freq, notes in bars:
            # Soft warm lullaby pad
            pad_len = int(4.0 * sr)
            start_p = int(bar_start * sr)
            for i in range(pad_len):
                if start_p + i >= total:
                    break
                t = i / sr
                env = math.sin(math.pi * (t / 4.0)) ** 0.7
                samples[start_p + i] += 0.085 * env * math.sin(2.0 * math.pi * bass_freq * t)
            for idx_n, freq in enumerate(notes):
                nt = _soft_tone(freq, 1.35, amp=0.11, sr=sr)
                st = int((bar_start + idx_n * 1.0) * sr)
                for i, v in enumerate(nt):
                    if st + i < total:
                        samples[st + i] += v

    elif mood == "curious":
        # Whimsical G-major celesta exploration (G -> Em -> C -> D)
        bars = [
            (0.0, 196.00, (783.99, 987.77, 1174.66, 987.77, 783.99, 880.00)),
            (4.0, 164.81, (659.25, 783.99, 987.77, 783.99, 659.25, 739.99)),
            (8.0, 261.63, (523.25, 659.25, 783.99, 1046.50, 783.99, 659.25)),
            (12.0, 293.66, (587.33, 739.99, 880.00, 1174.66, 880.00, 739.99)),
        ]
        for bar_start, bass_freq, notes in bars:
            for beat_off in (0.0, 2.0):
                bt = _soft_tone(bass_freq, 1.1, amp=0.13, sr=sr)
                st = int((bar_start + beat_off) * sr)
                for i, v in enumerate(bt):
                    if st + i < total:
                        samples[st + i] += v
            step_s = 4.0 / len(notes)
            for idx_n, freq in enumerate(notes):
                nt = _soft_tone(freq, 0.55, amp=0.095, sr=sr)
                st = int((bar_start + idx_n * step_s) * sr)
                for i, v in enumerate(nt):
                    if st + i < total:
                        samples[st + i] += v

    else:
        # Playful 120 BPM C-major pentatonic marimba bounce (C -> Am -> F -> G)
        chords = [
            (0.0, 261.63, (523.25, 659.25, 783.99, 659.25, 523.25, 783.99, 659.25, 587.33)),
            (4.0, 220.00, (440.00, 523.25, 659.25, 523.25, 440.00, 659.25, 523.25, 493.88)),
            (8.0, 174.61, (349.23, 440.00, 523.25, 440.00, 523.25, 659.25, 523.25, 440.00)),
            (12.0, 196.00, (392.00, 493.88, 587.33, 493.88, 587.33, 659.25, 587.33, 523.25)),
        ]
        for bar_start, bass_freq, arp_notes in chords:
            for beat_off in (0.0, 2.0):
                bt = _soft_tone(bass_freq, 1.4, amp=0.14, sr=sr)
                start = int((bar_start + beat_off) * sr)
                for i, v in enumerate(bt):
                    if start + i < total:
                        samples[start + i] += v

            for step_idx, note_freq in enumerate(arp_notes):
                nt = _soft_tone(note_freq, 0.42, amp=0.13 if step_idx % 2 == 0 else 0.09, sr=sr)
                start = int((bar_start + step_idx * 0.5) * sr)
                for i, v in enumerate(nt):
                    if start + i < total:
                        samples[start + i] += v

    # Subtle seamless loop boundary cross-taper (20ms)
    edge = int(0.02 * sr)
    for i in range(edge):
        g = i / max(1, edge)
        samples[i] *= g
        samples[total - 1 - i] *= g

    return _write_mono_wav(samples, output_path, sample_rate=sr)

