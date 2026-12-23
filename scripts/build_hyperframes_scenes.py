#!/usr/bin/env python3
"""Build Audio-First HyperFrames scene projects using the existing local Piper Noa integration."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

# Running a file under scripts/ puts that directory first on sys.path. Add the
# repository root explicitly so `python scripts/build_hyperframes_scenes.py`
# can import the application package in GitHub Actions and local shells.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
import sys

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app import pipeline

DEFAULT_STORYBOARD = PROJECT_ROOT / "assets" / "episodes" / "moonlit_meadow_18_scene.json"
DEFAULT_TEMPLATE = PROJECT_ROOT / "renderer" / "hyperframes" / "scene_template.html"
PIPER_ATTRIBUTION = (
    "קריינות בעברית: קול Noa מאת thewh1teagle (CC BY 4.0). "
    "מקור: https://huggingface.co/thewh1teagle/piper-he-noa | "
    "רישיון: https://creativecommons.org/licenses/by/4.0/."
)


def probe_audio_duration(audio_path: Path) -> float:
    """Read the exact WAV duration via ffprobe; fail closed on missing/invalid media."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise RuntimeError("ffprobe is required. Install FFmpeg before building HyperFrames scenes.")
    result = subprocess.run(
        [
            ffprobe,
            "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(audio_path),
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    try:
        duration = float(result.stdout.strip())
    except (TypeError, ValueError) as exc:
        raise RuntimeError(f"ffprobe returned an invalid duration for {audio_path}: {result.stdout!r}") from exc
    if duration <= 0:
        raise RuntimeError(f"Audio duration must be positive: {audio_path}")
    return duration


def _write_local_scene_image(scene: Any, output_path: Path) -> None:
    """Reuse approved local art only; this function never calls an image-generation API."""
    if scene.visual_role == "environment_broll":
        pipeline._create_procedural_environment_keyframe(
            output_path=output_path,
            scene_number=scene.scene_number,
            setting_time=scene.setting_time,
            image_prompt_en=scene.image_prompt_en,
        )
        return

    master = pipeline.CHARACTER_MASTER_REF_PATH
    if not master.is_file() or master.stat().st_size <= 0:
        raise FileNotFoundError(
            "The approved character master image is missing: "
            f"{master}. Refusing to call an external image provider."
        )
    pipeline._create_reused_scene_keyframe(
        master_image_path=master,
        output_path=output_path,
        scene_number=scene.scene_number,
        setting_time=scene.setting_time,
    )


def build_scenes(
    storyboard_path: Path = DEFAULT_STORYBOARD,
    limit: int = 0,
    output_dir: Path = PROJECT_ROOT / "out" / "hyperframes_scenes",
    template_path: Path = DEFAULT_TEMPLATE,
    force_tts: bool = False,
) -> list[dict[str, Any]]:
    """Create one self-contained HyperFrames project directory per selected storyboard scene."""
    if limit < 0:
        raise ValueError("--limit must be zero (all scenes) or a positive number.")
    if not storyboard_path.is_file():
        raise FileNotFoundError(f"Storyboard JSON not found: {storyboard_path}")
    if not template_path.is_file():
        raise FileNotFoundError(f"HyperFrames HTML template not found: {template_path}")

    storyboard = pipeline.Storyboard.model_validate_json(storyboard_path.read_text(encoding="utf-8"))
    scenes = storyboard.scenes[:limit] if limit else storyboard.scenes
    if not scenes:
        raise ValueError("The storyboard contains no scenes to render.")

    env = Environment(
        loader=FileSystemLoader(str(template_path.parent)),
        autoescape=select_autoescape(enabled_extensions=("html",)),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    template = env.get_template(template_path.name)
    output_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []

    for scene in scenes:
        scene_id = f"scene-{scene.scene_number:03d}"
        scene_dir = output_dir / scene_id
        assets_dir = scene_dir / "assets"
        assets_dir.mkdir(parents=True, exist_ok=True)

        image_path = assets_dir / "background.jpg"
        audio_path = assets_dir / "narration.wav"

        # Audio-first: create/reuse the Hebrew voice track before preparing the visual frame.
        if force_tts or not audio_path.is_file() or audio_path.stat().st_size < 1024:
            pipeline.generate_scene_narration(
                text_he=scene.narration_he,
                voice="Noa",
                output_path=audio_path,
                client=None,
                provider="piper-he-noa",
            )
        audio_duration = probe_audio_duration(audio_path)
        scene_duration = audio_duration + 0.8
        _write_local_scene_image(scene, image_path)

        html = template.render(
            scene_id=scene_id,
            scene_number=scene.scene_number,
            scene_title=scene.story_step or f"סצנה {scene.scene_number}",
            narration_he=scene.narration_he,
            image_src="assets/background.jpg",
            audio_src="assets/narration.wav",
            audio_duration=f"{audio_duration:.6f}",
            scene_duration=f"{scene_duration:.6f}",
        )
        (scene_dir / "index.html").write_text(html, encoding="utf-8")
        results.append(
            {
                "scene_number": scene.scene_number,
                "scene_id": scene_id,
                "scene_dir": str(scene_dir),
                "audio_duration": round(audio_duration, 3),
                "scene_duration": round(scene_duration, 3),
                "audio_file": str(audio_path),
                "image_file": str(image_path),
            }
        )

    (output_dir / "PIPER_ATTRIBUTION.txt").write_text(PIPER_ATTRIBUTION + "\n", encoding="utf-8")
    (output_dir / "build_manifest.json").write_text(
        json.dumps(
            {
                "storyboard": str(storyboard_path),
                "tts_provider": "piper-he-noa",
                "voice": "Noa",
                "scene_count": len(results),
                "scenes": results,
                "youtube_auto_upload": False,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Build Audio-First HyperFrames scenes with local Hebrew Piper Noa.")
    parser.add_argument("--storyboard", type=Path, default=DEFAULT_STORYBOARD)
    parser.add_argument("--limit", type=int, default=0, help="Build only the first N scenes (0 = all scenes).")
    parser.add_argument("--output-dir", type=Path, default=PROJECT_ROOT / "out" / "hyperframes_scenes")
    parser.add_argument("--template", type=Path, default=DEFAULT_TEMPLATE)
    parser.add_argument("--force-tts", action="store_true", help="Regenerate WAV files even when valid files exist.")
    args = parser.parse_args()

    built = build_scenes(
        storyboard_path=args.storyboard,
        limit=args.limit,
        output_dir=args.output_dir,
        template_path=args.template,
        force_tts=args.force_tts,
    )
    print(json.dumps({"scene_count": len(built), "scenes": built}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
