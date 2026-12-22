"""End-to-end $0 automated 3D AI Video episode runner via Kaggle Free GPU (30h/week).

Intended to run inside GitHub Actions (free, 7GB RAM) or locally:
1. Generates Hebrew storyboard, locked 16:9 scene keyframes, and Gemini 3.8 TTS WAVs.
2. Uploads scene keyframes + kit_manifest.json to a private Kaggle Dataset.
3. Pushes and runs kaggle/animate_episode.py on Kaggle's free NVIDIA GPU (LTX-Video).
4. Downloads the generated animated scene_XXX.mp4 clips from Kaggle.
5. Stitches all animated clips + Hebrew narration into a finished 720p MP4 via
   app.pipeline.assemble_video_from_kit() and optionally uploads to YouTube.

Required environment variables:
- GEMINI_API_KEY
- KAGGLE_USERNAME
- KAGGLE_KEY
Optional:
- AUTO_UPLOAD_ENABLED=true (+ YOUTUBE_UPLOAD_* & approved content_rights_manifest.json)
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.pipeline import Storyboard, assemble_video_from_kit, run_animation_kit_pipeline
from app.rights import publication_rights_readiness
from app.series import LAUNCH_EPISODES, suggest_new_episodes
from app.provider_entitlements import require_free_quota

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
logger = logging.getLogger("kaggle_runner")


def _run_kaggle(args: list[str], *, check: bool = True) -> subprocess.CompletedProcess:
    cmd = ["kaggle", *args]
    logger.info("Running: %s", " ".join(cmd))
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.stdout:
        logger.info(res.stdout.strip())
    if res.stderr:
        logger.warning(res.stderr.strip())
    if check and res.returncode != 0:
        raise RuntimeError(f"Kaggle CLI failed ({res.returncode}): {res.stderr or res.stdout}")
    return res


def _ensure_kaggle_dataset(username: str, slug: str, dataset_dir: Path) -> str:
    dataset_ref = f"{username}/{slug}"
    meta = {
        "title": "Kids YouTube Studio Active Episode",
        "id": dataset_ref,
        "licenses": [{"name": "unknown"}],
    }
    (dataset_dir / "dataset-metadata.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")

    # Check if the private dataset already exists before calling create (Kaggle CLI often exits 0 on 'already in use')
    status_check = _run_kaggle(["datasets", "status", dataset_ref], check=False)
    status_text = f"{status_check.stdout}\n{status_check.stderr}".lower()
    dataset_exists = status_check.returncode == 0 and any(
        state in status_text for state in ("ready", "pending")
    ) and "404" not in status_text and "error" not in status_text

    if dataset_exists:
        logger.info("Kaggle dataset %s already exists; uploading a new private version.", dataset_ref)
        ver_res = _run_kaggle(
            [
                "datasets",
                "version",
                "-p",
                str(dataset_dir),
                "-m",
                f"Episode batch {int(time.time())}",
                "--dir-mode",
                "zip",
            ]
        )
        ver_text = f"{ver_res.stdout}\n{ver_res.stderr}".strip()
        if "version error" in ver_text.lower():
            raise RuntimeError(f"Kaggle dataset version upload failed: {ver_text}")
    else:
        create_res = _run_kaggle(["datasets", "create", "-p", str(dataset_dir), "--dir-mode", "zip"], check=False)
        create_text = f"{create_res.stdout}\n{create_res.stderr}".strip()
        already_exists = any(phrase in create_text.lower() for phrase in ("already exists", "already in use"))
        if create_res.returncode != 0 or "creation error" in create_text.lower() or already_exists:
            if not already_exists:
                raise RuntimeError(
                    "Kaggle dataset creation failed; refusing to mask the error by "
                    f"attempting a version upload. Details: {create_text or 'no CLI output'}"
                )
            logger.info("Kaggle dataset already exists; uploading a new private version.")
            ver_res = _run_kaggle(
                [
                    "datasets",
                    "version",
                    "-p",
                    str(dataset_dir),
                    "-m",
                    f"Episode batch {int(time.time())}",
                    "--dir-mode",
                    "zip",
                ]
            )
            ver_text = f"{ver_res.stdout}\n{ver_res.stderr}".strip()
            if "version error" in ver_text.lower():
                raise RuntimeError(f"Kaggle dataset version upload failed: {ver_text}")

    # Wait until Kaggle finishes indexing the new dataset version (up to 60s)
    for _ in range(12):
        time.sleep(5)
        ready_check = _run_kaggle(["datasets", "status", dataset_ref], check=False)
        if "ready" in f"{ready_check.stdout}\n{ready_check.stderr}".lower():
            break
    return dataset_ref


def _push_and_wait_kaggle_kernel(
    username: str,
    kernel_slug: str,
    dataset_ref: str,
    staging_dir: Path,
    timeout_minutes: int = 55,
) -> Path:
    kernel_dir = staging_dir / "kernel"
    kernel_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(PROJECT_ROOT / "kaggle" / "animate_episode.py", kernel_dir / "animate_episode.py")
    shutil.copy2(PROJECT_ROOT / "app" / "video_routing.py", kernel_dir / "video_routing.py")

    kernel_meta = {
        "id": f"{username}/{kernel_slug}",
        "title": "Kids YouTube Studio I2V",
        "code_file": "animate_episode.py",
        "language": "python",
        "kernel_type": "script",
        "is_private": True,
        "enable_gpu": True,
        "enable_internet": True,
        "dataset_sources": [dataset_ref],
        "competition_sources": [],
        "kernel_sources": [],
    }
    (kernel_dir / "kernel-metadata.json").write_text(json.dumps(kernel_meta, indent=2), encoding="utf-8")

    push_res = _run_kaggle(["kernels", "push", "-p", str(kernel_dir)])
    push_combined = f"{push_res.stdout} {push_res.stderr}".strip()
    if "kernel push error" in push_combined.lower() or "error:" in push_combined.lower():
        raise RuntimeError(f"Kaggle kernel push failed immediately: {push_combined}")

    kernel_ref = f"{username}/{kernel_slug}"
    deadline = time.time() + timeout_minutes * 60
    time.sleep(20)
    consecutive_access_errors = 0
    while time.time() < deadline:
        status_res = _run_kaggle(["kernels", "status", kernel_ref], check=False)
        combined = f"{status_res.stdout} {status_res.stderr}".lower()
        if "complete" in combined:
            logger.info("Kaggle GPU kernel completed!")
            break
        if "error" in combined or "cancel" in combined:
            err_dir = staging_root_err = staging_dir / "kaggle_error_logs"
            err_dir.mkdir(parents=True, exist_ok=True)
            _run_kaggle(["kernels", "output", kernel_ref, "-p", str(err_dir)], check=False)
            log_snippets: list[str] = []
            for log_file in sorted(err_dir.rglob("*.log")):
                try:
                    content = log_file.read_text(encoding="utf-8", errors="replace")
                    log_snippets.append(f"=== {log_file.name} ===\n{content[-3000:]}")
                except OSError:
                    pass
            details = "\n".join(log_snippets)
            if details:
                logger.error("Kaggle kernel log tail:\n%s", details)
            raise RuntimeError(f"Kaggle GPU kernel failed: {combined.strip()}")
        if "cannot access kernel" in combined or "denied" in combined:
            consecutive_access_errors += 1
            if consecutive_access_errors >= 3:
                raise RuntimeError(f"Kaggle kernel is inaccessible after push: {combined.strip()}")
        else:
            consecutive_access_errors = 0
        time.sleep(30)
    else:
        raise TimeoutError(f"Kaggle GPU kernel timed out after {timeout_minutes} minutes.")

    output_dir = staging_dir / "kaggle_output"
    output_dir.mkdir(parents=True, exist_ok=True)
    _run_kaggle(["kernels", "output", kernel_ref, "-p", str(output_dir)])
    return output_dir



def validate_animated_scene_outputs(
    animated_clips: dict[int, Path],
    expected_scene_numbers: set[int],
) -> None:
    """Fail closed when Kaggle returns a partial/empty animation set.

    The generic assembly helper can intentionally render missing scenes as still
    images. The Kaggle episode workflow promises an animated episode, so it must
    verify every scene has a non-empty generated MP4 before assembly or upload.
    """
    if not expected_scene_numbers:
        raise RuntimeError("Kaggle animation output is incomplete; the storyboard contains no scenes.")
    missing = sorted(expected_scene_numbers - set(animated_clips))
    unexpected = sorted(set(animated_clips) - expected_scene_numbers)
    empty = sorted(
        scene_number
        for scene_number, clip_path in animated_clips.items()
        if not clip_path.is_file() or clip_path.stat().st_size <= 0
    )
    if missing or unexpected or empty:
        details = []
        if missing:
            details.append(f"missing scenes: {missing}")
        if unexpected:
            details.append(f"unexpected scenes: {unexpected}")
        if empty:
            details.append(f"empty or missing MP4 files: {empty}")
        raise RuntimeError(
            "Kaggle animation output is incomplete; refusing to assemble a partially "
            "static episode or upload it (" + "; ".join(details) + ")."
        )


def require_upload_enabled() -> None:
    """Require a separate explicit opt-in for any YouTube upload, including private."""
    if os.getenv("AUTO_UPLOAD_ENABLED", "false").strip().lower() != "true":
        raise RuntimeError(
            "YouTube upload blocked: AUTO_UPLOAD_ENABLED must be explicitly set to true. "
            "This gate is required even for private uploads; AUTO_PUBLISH_ENABLED controls public visibility separately."
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Run 100% automated $0 Kaggle GPU animated episode")
    parser.add_argument("--topic", default="", help="Hebrew episode topic (auto-suggested if empty)")
    parser.add_argument("--target-age", default="4-6")
    parser.add_argument("--duration-minutes", type=int, default=3, choices=[3, 4, 5])
    parser.add_argument("--scene-count", type=int, default=0, help="Exact scene count override (e.g. 3 for a fast test)")
    parser.add_argument("--video-engine", default="hybrid", choices=["hybrid", "ltx", "cogvideox"])
    parser.add_argument("--storyboard-json", default="", help="Optional local Storyboard JSON; skips paid/remote text generation.")
    parser.add_argument("--voice", default="Sulafat")
    parser.add_argument("--privacy-status", default="private", choices=["private", "unlisted", "public"])
    parser.add_argument("--auto-upload", action="store_true")
    parser.add_argument("--output-dir", default="output")
    args = parser.parse_args()

    username = os.getenv("KAGGLE_USERNAME", "").strip()
    kaggle_key = os.getenv("KAGGLE_KEY", "").strip()
    if not username or not kaggle_key:
        raise RuntimeError("Missing KAGGLE_USERNAME or KAGGLE_KEY environment variables.")
    gemini_key_present = bool(os.getenv("GEMINI_API_KEY", "").strip())
    tts_preference = os.getenv("KAGGLE_TTS_PROVIDER", "piper-he-noa").strip().lower()
    if not gemini_key_present and not args.storyboard_json.strip():
        raise RuntimeError("GEMINI_API_KEY is required for Gemini story generation; provide --storyboard-json to use a prepared script.")
    if not gemini_key_present and tts_preference in ("gemini", "gemini-tts"):
        raise RuntimeError("KAGGLE_TTS_PROVIDER requests Gemini but GEMINI_API_KEY is missing; use piper-he-noa or auto.")

    # Stop before creating datasets or launching a GPU kernel unless both compute
    # and the GitHub-hosted runner are covered by fresh, account-attested $0 quota.
    require_free_quota("KAGGLE_GPU", "kaggle-free-gpu")
    if os.getenv("GITHUB_ACTIONS", "").strip().lower() == "true":
        require_free_quota("GITHUB_ACTIONS", "github-hosted-runners")

    if args.auto_upload:
        require_upload_enabled()
        rights = publication_rights_readiness()
        if not rights["ready"]:
            raise RuntimeError("YouTube upload blocked by rights manifest: " + "; ".join(rights["reasons"]))
        if args.privacy_status == "public" and os.getenv("AUTO_PUBLISH_ENABLED", "false").lower() != "true":
            raise RuntimeError("Public publishing is disabled (AUTO_PUBLISH_ENABLED != true).")

    storyboard_override = None
    if args.storyboard_json.strip():
        storyboard_path = Path(args.storyboard_json).expanduser().resolve()
        if not storyboard_path.is_file():
            raise FileNotFoundError(f"Storyboard JSON not found: {storyboard_path}")
        storyboard_override = Storyboard.model_validate_json(
            storyboard_path.read_text(encoding="utf-8")
        )
        logger.info("Using supplied storyboard JSON: %s", storyboard_path)

    topic = args.topic.strip()
    if not topic and storyboard_override is not None:
        topic = storyboard_override.youtube_title
    elif not topic:
        ideas, _ = suggest_new_episodes(count=3, existing_titles=[e["title"] for e in LAUNCH_EPISODES])
        topic = ideas[0]["topic"]
        logger.info("Auto-selected episode topic: %s", topic)

    job_id = uuid.uuid4().hex[:12]
    staging_root = PROJECT_ROOT / "_kaggle_staging" / job_id
    kit_saved_dir = staging_root / "kit"
    dataset_upload_dir = staging_root / "dataset"
    out_dir = Path(args.output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    try:
        def preserve_kit(work_dir: Path, _zip_path: Path, manifest: dict) -> dict:
            kit_saved_dir.mkdir(parents=True, exist_ok=True)
            dataset_upload_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(work_dir / "kit_manifest.json", kit_saved_dir / "kit_manifest.json")
            shutil.copy2(work_dir / "kit_manifest.json", dataset_upload_dir / "kit_manifest.json")
            for entry in manifest["scenes"]:
                shutil.copy2(work_dir / entry["image_file"], kit_saved_dir / entry["image_file"])
                shutil.copy2(work_dir / entry["image_file"], dataset_upload_dir / entry["image_file"])
                shutil.copy2(work_dir / entry["audio_file"], kit_saved_dir / entry["audio_file"])
            return {}

        scene_override = args.scene_count if args.scene_count and args.scene_count > 0 else None
        logger.info(
            "Step 1/4: Preparing storyboard, locked character keyframes, and Hebrew TTS (scenes=%s, video_engine=%s)...",
            len(storyboard_override.scenes) if storyboard_override else (scene_override or f"{args.duration_minutes * 6} default"),
            args.video_engine,
        )
        run_animation_kit_pipeline(
            job_id=f"{job_id}a",
            topic=topic,
            target_age=args.target_age,
            duration_minutes=args.duration_minutes,
            voice=args.voice,
            series_character_lock=True,
            scene_count_override=scene_override,
            video_engine=args.video_engine,
            tts_provider=tts_preference,
            storyboard_override=storyboard_override,
            on_kit_ready_before_cleanup=preserve_kit,
        )

        logger.info("Step 2/4: Uploading scene keyframes to private Kaggle Dataset...")
        dataset_slug = os.getenv("KAGGLE_EPISODE_DATASET_SLUG", "kids-youtube-studio-episode")
        kernel_slug = os.getenv("KAGGLE_ANIMATOR_KERNEL_SLUG", "kids-youtube-studio-i2v")
        dataset_ref = _ensure_kaggle_dataset(username, dataset_slug, dataset_upload_dir)

        logger.info("Step 3/4: Running hybrid LTX / CogVideoX video generation on Kaggle Free GPU...")
        kaggle_out_dir = _push_and_wait_kaggle_kernel(username, kernel_slug, dataset_ref, staging_root)

        animated_clips: dict[int, Path] = {}
        for mp4 in sorted(kaggle_out_dir.rglob("scene_*.mp4")):
            digits = "".join(ch for ch in mp4.stem if ch.isdigit())
            if digits:
                animated_clips[int(digits)] = mp4
        kit_manifest = json.loads((kit_saved_dir / "kit_manifest.json").read_text(encoding="utf-8"))
        expected_scene_numbers = {int(entry["scene_number"]) for entry in kit_manifest.get("scenes", [])}
        validate_animated_scene_outputs(animated_clips, expected_scene_numbers)
        logger.info("Downloaded and validated %d animated MP4 clips from Kaggle GPU.", len(animated_clips))
        video_manifest = {}
        video_manifest_path = next(kaggle_out_dir.rglob("video_manifest.json"), None)
        if video_manifest_path is not None and video_manifest_path.is_file():
            video_manifest = json.loads(video_manifest_path.read_text(encoding="utf-8"))
            logger.info("Actual video providers used: %s", video_manifest.get("provider_counts", {}))
        else:
            logger.warning("Kaggle output did not include video_manifest.json; provider audit is incomplete.")

        logger.info("Step 4/4: Assembling final animated MP4 with synchronized Hebrew narration...")
        final_dest = out_dir / f"animated-episode-{job_id}.mp4"

        def copy_final(video_path: Path, _sb) -> dict:
            shutil.copy2(video_path, final_dest)
            return {"local_output": str(final_dest)}

        result = assemble_video_from_kit(
            job_id=f"{job_id}b",
            kit_dir=kit_saved_dir,
            animated_clips=animated_clips,
            privacy_status=args.privacy_status,
            auto_upload=args.auto_upload,
            on_complete_before_cleanup=copy_final,
        )
        result["video_engine"] = args.video_engine
        result["video_providers"] = video_manifest.get("provider_counts", {})
        result["video_provider_per_scene"] = video_manifest.get("providers", {})
        logger.info(
            "Finished! Output saved to %s (animated scenes: %d/%d; video providers=%s; TTS=%s)",
            final_dest,
            result["animated_scene_count"],
            result["scene_count"],
            result.get("video_providers", {}),
            result.get("tts_provider", "unknown"),
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    finally:
        shutil.rmtree(staging_root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
