"""End-to-end 2D TV Cartoon Episode Producer for GitHub Actions (4 vCPU, 16GB RAM, $0).

Runs the full `cartoon_tv` pipeline (multi-character Hebrew dialogue, articulated 2D rigs,
intro/outro bumpers, mood-adaptive ducked soundtrack, 9:16 vertical Short, and branded
1280x720 Thumbnail) and saves all finished artifacts into `--output-dir` so GitHub Actions
persists them for 14 days without Render Free CPU/RAM limits.

Required environment variable:
- GEMINI_API_KEY
Optional:
- YOUTUBE_UPLOAD_* (+ approved assets/content_rights_manifest.json) when --auto-upload is set
- CANVA_* for automatic Canva Brand Template thumbnails
"""

from __future__ import annotations

import argparse
import json
import logging
import shutil
import sys
import uuid
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.pipeline import Storyboard, run_video_pipeline
from app.rights import publication_rights_readiness
from app.series import LAUNCH_EPISODES

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("cartoon_runner")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Produce a 2D TV cartoon episode + 9:16 Short + Thumbnail.")
    parser.add_argument("--topic", default="", help="Hebrew episode topic (blank = launch episode #1).")
    parser.add_argument("--target-age", default="4-6", help="Target age range (e.g. 3-5, 4-6, 5-8).")
    parser.add_argument("--duration-minutes", type=int, default=4, choices=[1, 2, 3, 4, 5], help="Episode length in minutes (1-5).")
    parser.add_argument("--voice", default="Sulafat", help="Primary Gemini 3.8 TTS voice.")
    parser.add_argument("--show-subtitles", action="store_true", help="Burn Hebrew RTL subtitles onto the video.")
    parser.add_argument("--no-studio-mastering", action="store_true", help="Disable warm color grade + -14 LUFS audio mastering.")
    parser.add_argument("--studio-tts", action="store_true", help="Prefer Gemini 3.8 Flash TTS studio acting voice.")
    parser.add_argument("--use-lyria-music", action="store_true", help="Generate episode underscore with Lyria 3.5.")
    parser.add_argument("--use-omni-hero-shots", action="store_true", help="Animate Hero Shots with Gemini Omni 1.2 Flash.")
    parser.add_argument("--auto-upload", action="store_true", help="Upload finished episode to YouTube (requires approved rights).")
    parser.add_argument("--privacy-status", default="private", choices=["private", "unlisted", "public"])
    parser.add_argument("--output-dir", default="output", help="Directory for finished MP4, Short, Thumbnail, and metadata.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    topic = (args.topic or "").strip() or LAUNCH_EPISODES[0]["topic"]
    out_dir = Path(args.output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    auto_upload = bool(args.auto_upload)
    if auto_upload:
        rights = publication_rights_readiness()
        if not rights["ready"]:
            logger.warning(
                "Auto-upload requested but rights manifest is not approved (%s); producing downloadable files only.",
                "; ".join(rights["reasons"]),
            )
            auto_upload = False

    job_id = uuid.uuid4().hex[:12]
    saved_files: dict[str, str] = {}

    def on_progress(pct: int, message: str, _extra: dict | None = None) -> None:
        logger.info("[%3d%%] %s", pct, message)

    def copy_outputs(final_video_path: Path, storyboard: Storyboard) -> dict:
        work_dir = final_video_path.parent
        full_dest = out_dir / "episode_full_16x9.mp4"
        shutil.copy2(final_video_path, full_dest)
        saved_files["full_video"] = full_dest.name

        short_src = work_dir / "final_short_9x16.mp4"
        if short_src.is_file() and short_src.stat().st_size > 0:
            short_dest = out_dir / "episode_short_9x16.mp4"
            shutil.copy2(short_src, short_dest)
            saved_files["short_video"] = short_dest.name

        thumb_src = work_dir / "episode_thumbnail.jpg"
        if thumb_src.is_file() and thumb_src.stat().st_size > 0:
            thumb_dest = out_dir / "episode_thumbnail_1280x720.jpg"
            shutil.copy2(thumb_src, thumb_dest)
            saved_files["thumbnail"] = thumb_dest.name

        meta_dest = out_dir / "episode_metadata.json"
        meta_dest.write_text(
            json.dumps(
                {
                    "job_id": job_id,
                    "youtube_title": storyboard.youtube_title,
                    "youtube_description": storyboard.youtube_description,
                    "tags": storyboard.tags,
                    "scene_count": len(storyboard.scenes),
                    "files": saved_files,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        saved_files["metadata"] = meta_dest.name
        return {"saved_files": saved_files}

    logger.info(
        "Starting GitHub Actions cartoon_tv production (job=%s, duration=%dm, age=%s, subtitles=%s)",
        job_id,
        args.duration_minutes,
        args.target_age,
        args.show_subtitles,
    )
    result = run_video_pipeline(
        job_id=job_id,
        topic=topic,
        target_age=args.target_age,
        duration_minutes=args.duration_minutes,
        voice=args.voice,
        privacy_status=args.privacy_status,
        auto_upload=auto_upload,
        series_character_lock=True,
        animation_mode="cartoon_tv",
        show_subtitles=bool(args.show_subtitles),
        studio_mastering=not bool(args.no_studio_mastering),
        studio_tts_quality=True if args.studio_tts else None,
        use_lyria_music=True if args.use_lyria_music else None,
        use_omni_hero_shots=True if args.use_omni_hero_shots else None,
        progress_callback=on_progress,
        on_complete_before_cleanup=copy_outputs,
    )
    logger.info("Production finished! Result: %s", json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
