"""Produce a first MP4 without paid APIs, Kaggle GPU, or YouTube upload.

This is a CPU-only animated-storybook route: licensed Hebrew Piper narration,
locally reused character artwork, procedural environment keyframes, and FFmpeg
Ken Burns motion. It is not generative video; it is a safe first production
smoke test while external model quotas remain unverified.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.pipeline import Storyboard, assemble_video_from_kit, run_animation_kit_pipeline

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("free_cpu_episode")

DEFAULT_STORYBOARD = PROJECT_ROOT / "assets" / "episodes" / "moonlit_meadow_3_scene_smoke_test.json"
MASTER_CHARACTER = PROJECT_ROOT / "assets" / "world_kids_character_master.jpg"
PIPER_ATTRIBUTION = (
    "קריינות בעברית: קול Noa מאת thewh1teagle (CC BY 4.0). "
    "מקור: https://huggingface.co/thewh1teagle/piper-he-noa | "
    "רישיון: https://creativecommons.org/licenses/by/4.0/."
)


def verify_mp4(path: Path) -> dict:
    """Require a real, non-empty MP4 with a video stream and positive duration."""
    if not path.is_file() or path.stat().st_size < 10_000:
        raise RuntimeError(f"MP4 output is missing or unexpectedly small: {path}")
    result = subprocess.run(
        [
            "ffprobe", "-v", "error", "-show_streams", "-show_format",
            "-of", "json", str(path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    probe = json.loads(result.stdout)
    video_streams = [stream for stream in probe.get("streams", []) if stream.get("codec_type") == "video"]
    if not video_streams:
        raise RuntimeError("FFprobe did not find a video stream in the MP4.")
    duration = float(probe.get("format", {}).get("duration") or 0)
    size = int(probe.get("format", {}).get("size") or path.stat().st_size)
    if duration <= 0:
        raise RuntimeError("FFprobe reported a zero/invalid MP4 duration.")
    return {
        "duration_seconds": round(duration, 2),
        "size_bytes": size,
        "video_codec": video_streams[0].get("codec_name", "unknown"),
        "width": video_streams[0].get("width"),
        "height": video_streams[0].get("height"),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Create a free CPU-only Hebrew animated-storybook MP4; no paid APIs or GPU."
    )
    parser.add_argument("--storyboard-json", default=str(DEFAULT_STORYBOARD))
    parser.add_argument("--output-dir", default="output")
    args = parser.parse_args(argv)

    storyboard_value = (args.storyboard_json or "").strip() or str(DEFAULT_STORYBOARD)
    storyboard_path = Path(storyboard_value).expanduser().resolve()
    if not storyboard_path.is_file():
        raise FileNotFoundError(f"Storyboard JSON not found: {storyboard_path}")
    if not MASTER_CHARACTER.is_file() or MASTER_CHARACTER.stat().st_size == 0:
        raise RuntimeError(
            "Approved master character artwork is missing. Refusing to call an image API as a fallback."
        )

    storyboard = Storyboard.model_validate_json(storyboard_path.read_text(encoding="utf-8"))
    if len(storyboard.scenes) < 2:
        raise RuntimeError("At least two storyboard scenes are required.")
    output_dir = Path(args.output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    # Force local-only assets and licensed offline Hebrew TTS. No API credentials are passed.
    os.environ["KAGGLE_IMAGE_PROVIDER"] = "local_reuse"
    os.environ["GEMINI_IMAGE_FALLBACK_ENABLED"] = "false"
    os.environ["KAGGLE_TTS_PROVIDER"] = "piper-he-noa"
    os.environ["AUTO_UPLOAD_ENABLED"] = "false"
    os.environ["AUTO_PUBLISH_ENABLED"] = "false"

    job_id = uuid.uuid4().hex[:12]
    staging_root = Path("/tmp") / "kids-youtube-studio-free-cpu" / job_id
    kit_dir = staging_root / "kit"
    kit_dir.mkdir(parents=True, exist_ok=True)
    final_mp4 = output_dir / "first-free-episode.mp4"

    try:
        def preserve_kit(work_dir: Path, _zip_path: Path, manifest: dict) -> dict:
            shutil.copy2(work_dir / "kit_manifest.json", kit_dir / "kit_manifest.json")
            for entry in manifest["scenes"]:
                shutil.copy2(work_dir / entry["image_file"], kit_dir / entry["image_file"])
                shutil.copy2(work_dir / entry["audio_file"], kit_dir / entry["audio_file"])
            return {"local_kit": str(kit_dir)}

        logger.info(
            "Starting $0 CPU-only storybook production: %s (%d scenes).",
            storyboard.youtube_title,
            len(storyboard.scenes),
        )
        run_animation_kit_pipeline(
            job_id=f"{job_id}-kit",
            topic=storyboard.youtube_title,
            target_age="3-6",
            duration_minutes=1,
            voice="Leda",
            series_character_lock=True,
            video_engine="ltx",
            tts_provider="piper-he-noa",
            storyboard_override=storyboard,
            on_kit_ready_before_cleanup=preserve_kit,
        )

        if not (kit_dir / "kit_manifest.json").is_file():
            raise RuntimeError("Animation kit was not preserved; refusing to create an incomplete episode.")

        def copy_final(video_path: Path, _storyboard: Storyboard) -> dict:
            shutil.copy2(video_path, final_mp4)
            return {"local_output": str(final_mp4)}

        result = assemble_video_from_kit(
            job_id=f"{job_id}-assembly",
            kit_dir=kit_dir,
            animated_clips={},
            privacy_status="private",
            auto_upload=False,
            on_complete_before_cleanup=copy_final,
        )
        media = verify_mp4(final_mp4)
        metadata = {
            "title": storyboard.youtube_title,
            "scene_count": len(storyboard.scenes),
            "output_file": final_mp4.name,
            "verified_mp4": True,
            "render_mode": "CPU animated storybook (local keyframes + FFmpeg Ken Burns motion)",
            "video_generation_model": None,
            "external_ai_api_calls": False,
            "gpu_used": False,
            "kaggle_used": False,
            "youtube_uploaded": False,
            "auto_upload_enabled": False,
            "auto_publish_enabled": False,
            "tts_provider": "Piper Hebrew Noa",
            "tts_license_attribution": PIPER_ATTRIBUTION,
            **media,
        }
        (output_dir / "episode_production_manifest.json").write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        logger.info(
            "Verified MP4: %s | %.2fs | %s bytes | %d scenes | uploaded=false",
            final_mp4,
            media["duration_seconds"],
            media["size_bytes"],
            len(storyboard.scenes),
        )
        print(json.dumps({"production": metadata, "pipeline_result": result}, ensure_ascii=False, indent=2))
        return 0
    finally:
        shutil.rmtree(staging_root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
