"""Commercial-ready Gemini 3.8 TTS Audio & Lip-Sync Envelope Engine for Remotion."""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import struct
import sys
import wave
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.ai_media_studio import generate_lyria_music
from app.pipeline import _create_genai_tts_client, generate_scene_narration
from app.series import get_cast_speech_style, get_cast_voice
from app.sound_design import infer_episode_music_mood, synthesize_cartoon_music_bed, synthesize_sfx

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
logger = logging.getLogger("remotion_audio")


def extract_remotion_lip_sync(wav_path: Path, fps: int) -> list[str]:
    """Sample WAV RMS amplitude at `fps` and quantize into 'closed' | 'half' | 'open'."""
    with wave.open(str(wav_path), "rb") as wf:
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        framerate = wf.getframerate()
        nframes = wf.getnframes()
        raw = wf.readframes(nframes)

    if sampwidth != 2 or not raw:
        return ["closed"]

    samples = struct.unpack(f"<{len(raw) // 2}h", raw)
    if channels > 1:
        samples = samples[::channels]

    samples_per_frame = max(1, int(round(framerate / max(1, fps))))
    frame_count = max(1, int(math.ceil(len(samples) / samples_per_frame)))
    rms_list: list[float] = []

    for f_idx in range(frame_count):
        chunk = samples[f_idx * samples_per_frame : (f_idx + 1) * samples_per_frame]
        if not chunk:
            rms_list.append(0.0)
            continue
        step = max(1, len(chunk) // 120)
        sub = chunk[::step]
        rms_list.append(math.sqrt(sum(s * s for s in sub) / max(1, len(sub))))

    peak = max(rms_list) if rms_list else 0.0
    if peak < 1e-3:
        return ["closed"] * frame_count

    states: list[str] = []
    for i in range(frame_count):
        lo, hi = max(0, i - 1), min(frame_count, i + 2)
        norm = (sum(rms_list[lo:hi]) / (hi - lo)) / peak
        if norm < 0.12:
            states.append("closed")
        elif norm < 0.24:
            states.append("narrow")
        elif norm < 0.48:
            states.append("half")
        elif norm < 0.86:
            states.append("open")
        else:
            # Blend open/wide on sustained high energy for natural jaw articulation
            states.append("wide" if i % 2 == 1 else "open")
    return states


def enrich_episode_with_audio(episode_path: Path, public_dir: Path) -> dict:
    """Synthesize Gemini 3.8 TTS WAVs + lip_sync arrays + original music bed for every scene."""
    episode = json.loads(episode_path.read_text(encoding="utf-8"))
    fps = int(episode.get("fps") or 30)
    audio_dir = public_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)

    tts_client = _create_genai_tts_client()

    # Prefer Lyria 3.5 original studio music when ENABLE_LYRIA_MUSIC=true, with $0 fallback
    mood = infer_episode_music_mood(episode.get("title", ""), "")
    lyria_enabled = os.getenv("ENABLE_LYRIA_MUSIC", "false").strip().lower() == "true"
    bed_path = audio_dir / "bg_bed.wav"
    if lyria_enabled:
        try:
            lyria_mp3 = audio_dir / "bg_bed_lyria.mp3"
            generate_lyria_music(output_path=lyria_mp3, mood=mood, output_format="mp3")
            episode["bg_music_file"] = "audio/bg_bed_lyria.mp3"
            logger.info("Using Lyria 3.5 studio music bed (%s)", mood)
        except Exception as lyria_exc:
            logger.warning("Lyria 3.5 music failed (%s); falling back to $0 procedural bed.", lyria_exc)
            synthesize_cartoon_music_bed(bed_path, loop_seconds=16.0, mood=mood)
            episode["bg_music_file"] = "audio/bg_bed.wav"
    else:
        synthesize_cartoon_music_bed(bed_path, loop_seconds=16.0, mood=mood)
        episode["bg_music_file"] = "audio/bg_bed.wav"

    for s_idx, scene in enumerate(episode.get("scenes", []), start=1):
        story = scene.get("story_object") or {}
        effects = {"place": "pop", "fall": "boing", "build": "pop", "roll": "pop",
                   "open": "chime", "close": "pop", "water": "sparkle"}
        effect = effects.get(story.get("motion"))
        if story.get("kind", "none") != "none" and effect:
            fname = f"sc_{s_idx:02d}_story.wav"
            if synthesize_sfx(effect, audio_dir / fname):
                story["sfx_file"] = f"audio/{fname}"
        cursor_ms = 220
        for d_idx, dlg in enumerate(scene.get("dialogues", []), start=1):
            speaker = dlg.get("speaker", "numi")
            cast_key = "hero" if speaker == "numi" else speaker
            voice = dlg.get("voice") or get_cast_voice(cast_key, "Leda")
            style = get_cast_speech_style(cast_key, dlg.get("emotion", "calm"))

            fname = f"sc_{s_idx:02d}_d_{d_idx:02d}.wav"
            wav_out = audio_dir / fname
            logger.info("Synthesizing %s (%s): %s", fname, voice, dlg.get("text", "")[:48])
            dur_sec = generate_scene_narration(
                text_he=dlg.get("text", ""),
                voice=voice,
                output_path=wav_out,
                client=tts_client,
                style_override=style,
            )
            dur_ms = max(900, int(round(dur_sec * 1000)))
            dlg["start_ms"] = cursor_ms
            dlg["duration_ms"] = dur_ms
            dlg["audio_file"] = f"audio/{fname}"
            dlg["lip_sync"] = extract_remotion_lip_sync(wav_out, fps=fps)
            cursor_ms += dur_ms + 340

        scene["duration_ms"] = max(2000, cursor_ms + 300)

    episode_path.write_text(json.dumps(episode, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info("Enriched %s with TTS audio + lip_sync (%d scenes, mood=%s)", episode_path, len(episode["scenes"]), mood)
    return episode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Synthesize Gemini 3.8 TTS audio & lip_sync for Remotion episode.json.")
    parser.add_argument("--episode", default="remotion/episode.json")
    parser.add_argument("--public-dir", default="remotion/public")
    args = parser.parse_args(argv)
    enrich_episode_with_audio(Path(args.episode), Path(args.public_dir))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
