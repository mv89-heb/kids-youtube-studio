"""FastAPI web server for kids-youtube-studio."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import shutil
import threading
import time
import uuid
from collections import defaultdict, deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Optional

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.auth import (  # noqa: F401  (re-exported for compatibility)
    _AUTH_FAILURE_LIMIT,
    _AUTH_FAILURE_WINDOW_SECONDS,
    _SESSION_COOKIE_NAME,
    _SESSION_TTL_SECONDS,
    _auth_failures,
    _auth_failures_lock,
    _auth_rate_limited,
    _basic_auth,
    _clear_auth_failures,
    _client_ip,
    _create_session_token,
    _is_https_request,
    _record_auth_failure,
    _safe_next_path,
    _verify_session_token,
    require_studio_auth,
)
from app.ai_media_studio import get_ai_media_readiness
from app.canva_client import (
    check_canva_connection,
    export_thumbnail_to_canva_design,
    get_canva_readiness,
)
from app.pipeline import (
    ALLOWED_VOICES,
    Storyboard,
    assemble_video_from_kit,
    generate_storyboard,
    is_bg_music_ready,
    normalize_voice,
    run_animation_kit_pipeline,
    run_video_pipeline,
)
from app.local_episode import run_local_episode
from app.youtube_uploader import check_youtube_oauth
from app.rights import publication_rights_readiness
from app.video_hub import evaluate_execution, list_providers
from app.video_hub_planner import build_episode_plan
from app import video_hub_store
from app.video_hub_integrations import list_integrations, route_scene_preview
from app.provider_entitlements import ProviderExecutionBlocked, require_free_quota
from app import automation_store
from app.job_store import create_job_store_from_env
from app.series import (
    LAUNCH_EPISODES,
    SERIES_NAME_HE,
    SERIES_TAGLINE_HE,
    suggest_new_episodes,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

app = FastAPI(
    title="kids-youtube-studio",
    description="סטודיו אוטומטי ליצירת סרטוני יוטיוב לילדים בעברית",
    version="1.0.0",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

@app.get("/api/video-hub/providers", dependencies=[Depends(require_studio_auth)])
async def video_hub_providers():
    """Return the provider catalog without exposing secrets or claiming unverified free access."""
    providers = list_providers()
    quota_checks = get_ai_media_readiness().get("quota_status", {})
    counts = {}
    for provider in providers:
        status = provider["status"]
        counts[status] = counts.get(status, 0) + 1
    return {
        "monetary_ceiling_usd": 0.0,
        "generation_enabled": False,
        "provider_count": len(providers),
        "status_counts": counts,
        "quota_checks": quota_checks,
        "providers": providers,
        "policy": [
            "Unknown or stale quota blocks execution.",
            "Website credits never imply API credits.",
            "No paid fallback, trials, purchases or card entry.",
            "Provider execution remains disabled until trusted server-side quota and license evidence are configured.",
        ],
    }


@app.get("/api/video-hub/integrations", dependencies=[Depends(require_studio_auth)])
async def video_hub_integrations():
    """List candidate integrations without implying they are connected or free."""
    integrations = list_integrations()
    return {
        "count": len(integrations),
        "automatic_execution": False,
        "monetary_ceiling_usd": 0.0,
        "integrations": integrations,
    }


@app.post("/api/video-hub/route-preview", dependencies=[Depends(require_studio_auth)])
async def video_hub_route_preview(payload: dict):
    """Preview automatic scene routing; browser input can never authorize provider execution."""
    task = str(payload.get("task", "image_to_video")).strip()
    scene_kind = str(payload.get("scene_kind", "character_action")).strip()
    try:
        return route_scene_preview(task, scene_kind, trusted_evidence={})
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@app.post("/api/video-hub/preflight", dependencies=[Depends(require_studio_auth)])
async def video_hub_preflight(payload: dict):
    """Evaluate a proposed operation without accepting client-supplied quota/license evidence."""
    provider_id = str(payload.get("provider_id", "")).strip()
    task = str(payload.get("task", "")).strip()
    if not provider_id or len(provider_id) > 80 or not task or len(task) > 80:
        raise HTTPException(status_code=422, detail="נדרש provider_id ו-task תקינים.")
    decision = evaluate_execution(
        provider_id,
        task,
        quota=None,
        license_approved=False,
    )
    return decision.public_dict()


@app.post("/api/video-hub/plan", dependencies=[Depends(require_studio_auth)])
async def video_hub_plan(
    payload: dict,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    """Create a CPU-only long-form scene plan; this endpoint never renders media."""
    duration = payload.get("duration_minutes", 5)
    scene_duration = payload.get("scene_duration_seconds", 10)
    segment_minutes = payload.get("segment_minutes", 5)
    if any(isinstance(value, bool) or not isinstance(value, int) for value in (duration, scene_duration, segment_minutes)):
        raise HTTPException(status_code=422, detail="משך הפרק ומשך הסצנה חייבים להיות מספרים שלמים.")
    key = (idempotency_key or "").strip()
    if key and not re.fullmatch(r"[A-Za-z0-9._:-]{8,128}", key):
        raise HTTPException(status_code=422, detail="מפתח Idempotency-Key אינו תקין.")
    try:
        plan = build_episode_plan(
            duration,
            scene_duration_seconds=scene_duration,
            segment_minutes=segment_minutes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    if os.getenv("DATABASE_URL", "").strip():
        job_id = uuid.uuid5(uuid.NAMESPACE_URL, f"video-hub:{key}").hex if key else uuid.uuid4().hex
        topic = str(payload.get("topic", "")).strip()[:260] or None
        try:
            video_hub_store.ensure_schema()
            created = video_hub_store.create_plan(job_id, plan, topic=topic)
            if created:
                plan["job_id"] = job_id
                plan["persistence_status"] = "saved"
            elif key:
                existing = video_hub_store.get_job(job_id)
                if not existing:
                    plan["persistence_status"] = "not_saved_duplicate"
                elif existing.get("topic") != topic or existing.get("plan") != plan:
                    raise HTTPException(
                        status_code=409,
                        detail="מפתח הבקשה כבר שימש ליצירת תוכנית אחרת. יש ליצור בקשה חדשה.",
                    )
                else:
                    plan["job_id"] = job_id
                    plan["persistence_status"] = "already_saved"
            else:
                plan["persistence_status"] = "not_saved_duplicate"
        except HTTPException:
            raise
        except Exception as exc:
            logger.warning("AI Video Hub plan could not be persisted: %s", type(exc).__name__)
            plan["persistence_status"] = "database_unavailable"
    else:
        plan["persistence_status"] = "database_not_configured"
    return plan


@app.get("/api/video-hub/jobs/{job_id}", dependencies=[Depends(require_studio_auth)])
async def video_hub_get_job(job_id: str):
    if not re.fullmatch(r"(?:[a-f0-9]{12}|[a-f0-9]{32})", job_id):
        raise HTTPException(status_code=422, detail="מזהה משימה לא תקין.")
    if not os.getenv("DATABASE_URL", "").strip():
        raise HTTPException(status_code=503, detail="מסד הנתונים אינו מוגדר.")
    try:
        video_hub_store.ensure_schema()
        job = video_hub_store.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="תוכנית הפרק לא נמצאה.")
        scenes = video_hub_store.list_scenes(job_id)
        return {"job": job, "scenes": scenes}
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Could not load AI Video Hub job %s", job_id)
        raise HTTPException(status_code=503, detail="לא ניתן לקרוא את מצב המשימה כרגע.") from exc


@app.exception_handler(StarletteHTTPException)
async def studio_http_exception_handler(request: Request, exc: StarletteHTTPException):
    accept = (request.headers.get("accept") or "").lower()
    if (
        exc.status_code == 401
        and "text/html" in accept
        and not request.url.path.startswith("/api/")
    ):
        return templates.TemplateResponse(
            request=request,
            name="login.html",
            context={"error": None, "next_path": _safe_next_path(request.url.path)},
            status_code=401,
            headers=dict(exc.headers or {}),
        )
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
        headers=dict(exc.headers or {}),
    )


@app.get("/login", response_class=HTMLResponse)
async def studio_login_page(request: Request, next: str = "/"):
    expected_password = os.getenv("STUDIO_ACCESS_PASSWORD", "").strip()
    if not expected_password:
        raise HTTPException(
            status_code=503,
            detail="הסטודיו נעול: מנהל המערכת חייב להגדיר STUDIO_ACCESS_PASSWORD ב-Render.",
        )
    if _verify_session_token(request.cookies.get(_SESSION_COOKIE_NAME), expected_password):
        return RedirectResponse(url=_safe_next_path(next), status_code=303)
    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"error": None, "next_path": _safe_next_path(next)},
    )


@app.post("/login", response_class=HTMLResponse)
async def studio_login_submit(
    request: Request,
    username: str = Form("admin"),
    password: str = Form(""),
    next_path: str = Form("/"),
):
    expected_password = os.getenv("STUDIO_ACCESS_PASSWORD", "").strip()
    if not expected_password:
        raise HTTPException(
            status_code=503,
            detail="הסטודיו נעול: מנהל המערכת חייב להגדיר STUDIO_ACCESS_PASSWORD ב-Render.",
        )
    if _auth_rate_limited(request, username):
        return templates.TemplateResponse(
            request=request,
            name="login.html",
            context={
                "error": "יותר מדי ניסיונות כניסה כושלים. נסה שוב בעוד מספר דקות.",
                "next_path": _safe_next_path(next_path),
            },
            status_code=429,
            headers={"Retry-After": str(_AUTH_FAILURE_WINDOW_SECONDS)},
        )
    valid = (
        secrets.compare_digest(username.strip(), "admin")
        and secrets.compare_digest(password, expected_password)
    )
    if not valid:
        _record_auth_failure(request, username)
        return templates.TemplateResponse(
            request=request,
            name="login.html",
            context={
                "error": "שם משתמש או סיסמה שגויים. בדוק את STUDIO_ACCESS_PASSWORD ונסה שוב.",
                "next_path": _safe_next_path(next_path),
            },
            status_code=401,
        )
    _clear_auth_failures(request, username)
    response = RedirectResponse(url=_safe_next_path(next_path), status_code=303)
    response.set_cookie(
        key=_SESSION_COOKIE_NAME,
        value=_create_session_token(expected_password),
        max_age=_SESSION_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=_is_https_request(request),
        path="/",
    )
    return response


@app.post("/logout")
async def studio_logout():
    response = RedirectResponse(url="/login", status_code=303)
    response.delete_cookie(key=_SESSION_COOKIE_NAME, path="/")
    return response


@app.get("/video-hub", dependencies=[Depends(require_studio_auth)], response_class=HTMLResponse)
async def video_hub_page():
    """Serve the authenticated AI Video Hub provider dashboard."""
    return FileResponse(BASE_DIR / "templates" / "video_hub.html", media_type="text/html")


@app.get("/cinematic-world", dependencies=[Depends(require_studio_auth)], response_class=HTMLResponse)
async def cinematic_world_preview():
    """Serve the procedural world preview for the studio operator."""
    return FileResponse(BASE_DIR / "app" / "cinematic_world.html", media_type="text/html")


@app.get("/cinematic-transitions", dependencies=[Depends(require_studio_auth)], response_class=HTMLResponse)
async def cinematic_transitions_preview():
    """Serve the staged screen-dive preview."""
    return FileResponse(BASE_DIR / "app" / "cinematic_transitions.html", media_type="text/html")


@app.get("/cinematic-story", dependencies=[Depends(require_studio_auth)], response_class=HTMLResponse)
async def cinematic_story_preview():
    """Serve the scroll-driven story reveal."""
    return FileResponse(BASE_DIR / "app" / "cinematic_story.html", media_type="text/html")


@app.get("/cinematic-score", dependencies=[Depends(require_studio_auth)])
async def cinematic_score_preview():
    """Serve the original soundtrack preview."""
    return FileResponse(BASE_DIR / "assets" / "cinematic" / "score.mp3", media_type="audio/mpeg")


@app.get("/cinematic-media/{device}", dependencies=[Depends(require_studio_auth)])
async def cinematic_screen_photo(device: str):
    if device not in {"laptop", "phone"}:
        raise HTTPException(status_code=404)
    return FileResponse(BASE_DIR / "assets" / "cinematic" / f"{device}.jpg", media_type="image/jpeg")


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    # The authenticated cinematic previews embed only this same-origin world.
    response.headers["X-Frame-Options"] = "SAMEORIGIN" if request.url.path == "/cinematic-world" else "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Cache-Control"] = "no-store"
    return response

# Job state: in-memory cache (same dict shape the Worker has always used)
# write-through to a durable store (app.job_store). With DATABASE_URL set
# (external free Postgres) state survives a Render restart; without it the
# store is local SQLite (JOB_STORE_DB_PATH/DATA_DIR) or memory-only.
# Video files themselves stay short-lived in /tmp by design; only job
# state and artifact metadata are persisted. See docs/DURABLE_STORAGE_HE.md.
_JOBS_LOCK = threading.Lock()
_JOBS: dict[str, dict] = {}
try:
    _JOB_STORE = create_job_store_from_env()
except Exception:
    logger.exception("Invalid job-store configuration; falling back to memory-only job state")
    from app.job_store import MemoryJobStore

    _JOB_STORE = MemoryJobStore()
if not _JOB_STORE.render_durable:
    logger.warning(
        "Job store backend=%s is not Render-durable: job state will not survive "
        "a Render restart/redeploy. Set DATABASE_URL to an external free "
        "Postgres to make it durable (docs/DURABLE_STORAGE_HE.md).",
        _JOB_STORE.backend,
    )
MAX_STORED_JOBS = 25
EXPORT_DIR = Path(os.getenv("EXPORT_DIR", "/tmp/kids-youtube-studio-exports"))
KIT_DIR = Path(os.getenv("KIT_DIR", "/tmp/kids-youtube-studio-kits"))
EXPORT_TTL_SECONDS = 12 * 60 * 60
MAX_EXPORT_FILES = 3
MAX_STORED_KITS = 2
MAX_UPLOAD_CLIPS = 30
MAX_CLIP_BYTES = 45 * 1024 * 1024
_EXPORTS: dict[str, Path] = {}
_SHORT_EXPORTS: dict[str, Path] = {}
_THUMB_EXPORTS: dict[str, Path] = {}
_KITS: dict[str, dict] = {}
_JOB_ID_RE = re.compile(r"^[a-f0-9]{8,32}$")


def _persist_job_snapshot(job: dict) -> None:
    """Write-through one job record; storage failure never breaks a job."""
    try:
        _JOB_STORE.upsert_job(job)
    except Exception:
        logger.exception("Could not persist job %s state", job.get("job_id"))


def _persist_job(job_id: str) -> None:
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        snapshot = dict(job) if job else None
    if snapshot is not None:
        _persist_job_snapshot(snapshot)


def _persist_all_jobs() -> None:
    """Persist every cached job (covers creation + stale-job sweep) and prune."""
    with _JOBS_LOCK:
        snapshots = [dict(job) for job in _JOBS.values()]
    for snapshot in snapshots:
        _persist_job_snapshot(snapshot)
    try:
        _JOB_STORE.prune_jobs(keep=MAX_STORED_JOBS)
    except Exception:
        logger.exception("Could not prune stored jobs")


def _record_artifact(job_id: str, kind: str, path: Path, **extra) -> None:
    """Record artifact metadata only -- never the video file itself."""
    try:
        _JOB_STORE.upsert_artifact(
            {
                "job_id": job_id,
                "kind": kind,
                "filename": path.name,
                "size_bytes": path.stat().st_size if path.is_file() else 0,
                "created_at_ts": time.time(),
                "expires_at_ts": time.time() + EXPORT_TTL_SECONDS,
                **extra,
            }
        )
    except Exception:
        logger.exception("Could not record %s artifact metadata for job %s", kind, job_id)


def _forget_artifact(job_id: str, kind: str) -> None:
    try:
        _JOB_STORE.delete_artifact(job_id, kind)
    except Exception:
        logger.exception("Could not delete %s artifact metadata for job %s", kind, job_id)


def _hydrate_from_job_store() -> None:
    """Restore job state + artifact metadata after a restart.

    Jobs that were queued/running when the process died cannot resume
    (their worker thread is gone), so they are marked failed with a
    clear restart reason instead of blocking the queue forever.
    Artifact files live in /tmp: metadata whose file is gone (fresh
    container) is dropped, and downloads then correctly return 404.
    """
    try:
        stored_jobs = _JOB_STORE.list_jobs(limit=MAX_STORED_JOBS)
    except Exception:
        logger.exception("Could not load stored jobs; starting with empty job state")
        return
    now_str = datetime.now().strftime("%H:%M:%S")
    for job in stored_jobs:
        job_id = str(job.get("job_id") or "")
        if not job_id:
            continue
        if job.get("status") in {"queued", "running"}:
            job["status"] = "failed"
            job["message"] = "המשימה הופסקה עקב הפעלה מחדש של השרת."
            job["error"] = "Interrupted by server restart; please run the job again."
            job["updated_at"] = now_str
            _persist_job_snapshot(job)
        _JOBS[job_id] = job
    try:
        artifacts = _JOB_STORE.list_artifacts()
    except Exception:
        logger.exception("Could not load stored artifact metadata")
        return
    caches = {"video": _EXPORTS, "short": _SHORT_EXPORTS, "thumbnail": _THUMB_EXPORTS}
    for artifact in artifacts:
        job_id = str(artifact.get("job_id") or "")
        kind = str(artifact.get("kind") or "")
        if float(artifact.get("expires_at_ts") or 0) < time.time():
            _forget_artifact(job_id, kind)
            continue
        if kind in caches:
            candidate = EXPORT_DIR / str(artifact.get("filename") or "")
            if candidate.is_file():
                caches[kind][job_id] = candidate
            else:
                _forget_artifact(job_id, kind)
        elif kind == "kit":
            kit_dir = KIT_DIR / job_id
            if (kit_dir / "kit_manifest.json").is_file():
                _KITS[job_id] = {
                    "kit_id": job_id,
                    "dir": kit_dir,
                    "zip_path": kit_dir / f"animation_kit_{job_id}.zip",
                    "youtube_title": artifact.get("youtube_title", ""),
                    "scene_count": artifact.get("scene_count", 0),
                    "created_at": artifact.get("created_at", ""),
                }
            else:
                _forget_artifact(job_id, kind)
    if stored_jobs:
        logger.info(
            "Restored %d job record(s) from %s job store",
            len(_JOBS),
            _JOB_STORE.backend,
        )


_hydrate_from_job_store()


def _evict_export_bundle(primary_mp4: Path) -> None:
    """Remove a primary export MP4 along with its matching 9:16 Short and Thumbnail."""
    old_id = primary_mp4.stem
    for path in (
        primary_mp4,
        EXPORT_DIR / f"{old_id}_short.mp4",
        EXPORT_DIR / f"{old_id}_thumb.jpg",
    ):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            logger.warning("Could not remove old export file %s", path.name)
    _EXPORTS.pop(old_id, None)
    _SHORT_EXPORTS.pop(old_id, None)
    _THUMB_EXPORTS.pop(old_id, None)
    for kind in ("video", "short", "thumbnail"):
        _forget_artifact(old_id, kind)


def _preserve_generated_video(job_id: str, source_path: Path) -> dict:
    """Keep a short-lived downloadable copy outside the per-job temp directory."""
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    now = time.time()
    candidates = sorted(
        [p for p in EXPORT_DIR.glob("*.mp4") if not p.stem.endswith("_short")],
        key=lambda item: item.stat().st_mtime,
    )
    for candidate in list(candidates):
        try:
            if now - candidate.stat().st_mtime > EXPORT_TTL_SECONDS:
                _evict_export_bundle(candidate)
                candidates.remove(candidate)
        except OSError:
            logger.warning("Could not expire old video export %s", candidate.name)
    while len(candidates) >= MAX_EXPORT_FILES:
        oldest = candidates.pop(0)
        _evict_export_bundle(oldest)
    destination = EXPORT_DIR / f"{job_id}.mp4"
    shutil.copy2(source_path, destination)
    _EXPORTS[job_id] = destination
    _record_artifact(job_id, "video", destination)
    meta: dict = {"download_url": f"/api/download/{job_id}", "download_expires_in_hours": 12}

    short_src = source_path.parent / "final_short_9x16.mp4"
    if short_src.is_file() and short_src.stat().st_size > 0:
        short_dest = EXPORT_DIR / f"{job_id}_short.mp4"
        shutil.copy2(short_src, short_dest)
        _SHORT_EXPORTS[job_id] = short_dest
        _record_artifact(job_id, "short", short_dest)
        meta["short_download_url"] = f"/api/download-short/{job_id}"

    thumb_src = source_path.parent / "episode_thumbnail.jpg"
    if thumb_src.is_file() and thumb_src.stat().st_size > 0:
        thumb_dest = EXPORT_DIR / f"{job_id}_thumb.jpg"
        shutil.copy2(thumb_src, thumb_dest)
        _THUMB_EXPORTS[job_id] = thumb_dest
        _record_artifact(job_id, "thumbnail", thumb_dest)
        meta["thumbnail_download_url"] = f"/api/download-thumbnail/{job_id}"

    return meta


def _preserve_animation_kit(job_id: str, source_work_dir: Path, zip_path: Path, manifest: dict) -> dict:
    """Persist a short-lived Animation Kit directory + ZIP outside /tmp/{job_id}."""
    KIT_DIR.mkdir(parents=True, exist_ok=True)
    now = time.time()
    existing_dirs = sorted(
        [p for p in KIT_DIR.iterdir() if p.is_dir()],
        key=lambda item: item.stat().st_mtime,
    )
    for old_dir in list(existing_dirs):
        try:
            if now - old_dir.stat().st_mtime > EXPORT_TTL_SECONDS:
                shutil.rmtree(old_dir, ignore_errors=True)
                existing_dirs.remove(old_dir)
                _KITS.pop(old_dir.name, None)
                _forget_artifact(old_dir.name, "kit")
        except OSError:
            logger.warning("Could not expire old kit %s", old_dir.name)
    while len(existing_dirs) >= MAX_STORED_KITS:
        oldest = existing_dirs.pop(0)
        shutil.rmtree(oldest, ignore_errors=True)
        _KITS.pop(oldest.name, None)
        _forget_artifact(oldest.name, "kit")

    dest_dir = KIT_DIR / job_id
    if dest_dir.exists():
        shutil.rmtree(dest_dir, ignore_errors=True)
    dest_dir.mkdir(parents=True, exist_ok=True)

    shutil.copy2(source_work_dir / "kit_manifest.json", dest_dir / "kit_manifest.json")
    shutil.copy2(source_work_dir / "motion_prompts.txt", dest_dir / "motion_prompts.txt")
    dest_zip = dest_dir / f"animation_kit_{job_id}.zip"
    shutil.copy2(zip_path, dest_zip)
    for entry in manifest.get("scenes") or []:
        for key in ("image_file", "audio_file"):
            fname = entry.get(key)
            if fname and (source_work_dir / fname).is_file():
                shutil.copy2(source_work_dir / fname, dest_dir / fname)

    kit_meta = {
        "kit_id": job_id,
        "dir": dest_dir,
        "zip_path": dest_zip,
        "youtube_title": manifest.get("youtube_title", ""),
        "scene_count": manifest.get("scene_count", 0),
        "created_at": _now_full_24h(),
    }
    _KITS[job_id] = kit_meta
    _record_artifact(
        job_id,
        "kit",
        dest_zip,
        youtube_title=kit_meta["youtube_title"],
        scene_count=kit_meta["scene_count"],
        created_at=kit_meta["created_at"],
    )
    return {
        "kit_download_url": f"/api/download-kit/{job_id}",
        "kit_expires_in_hours": 12,
    }


def _resolve_kit_dir(kit_id: str) -> Optional[Path]:
    if not _JOB_ID_RE.match(kit_id or ""):
        return None
    cached = _KITS.get(kit_id)
    if cached and Path(cached["dir"]).is_dir():
        return Path(cached["dir"])
    candidate = KIT_DIR / kit_id
    if candidate.is_dir() and (candidate / "kit_manifest.json").is_file():
        return candidate
    return None


def _extract_scene_number_from_filename(filename: str, fallback_index: int) -> int:
    """Extract 1-based scene number from names like scene_003.mp4 or 03.mp4."""
    stem = Path(filename or "").stem
    match = re.search(r"(?:scene[_-]?)?(\d{1,3})", stem, re.IGNORECASE)
    if match:
        num = int(match.group(1))
        if num >= 1:
            return num
    return fallback_index


def _now_24h() -> str:
    return datetime.now().strftime("%H:%M:%S")


def _now_full_24h() -> str:
    return datetime.now().strftime("%d/%m/%Y %H:%M:%S")


def _env_readiness() -> dict:
    gemini_key_configured = bool(os.getenv("GEMINI_API_KEY", "").strip())
    ai_media = get_ai_media_readiness()
    gemini_ready = gemini_key_configured and ai_media.get("free_quota_ready", False)
    youtube_ready = (
        all(bool(os.getenv(key, "").strip()) for key in (
            "YOUTUBE_UPLOAD_CLIENT_ID",
            "YOUTUBE_UPLOAD_CLIENT_SECRET",
            "YOUTUBE_UPLOAD_REFRESH_TOKEN",
        ))
        and os.getenv("YOUTUBE_UPLOAD_PROJECT_ID", "").strip().startswith("mfk110-")
    )
    bg_music_ready = is_bg_music_ready()
    canva = get_canva_readiness()
    github_cloud_ready = bool(os.getenv("GITHUB_ACTIONS_TOKEN", "").strip())
    rights = publication_rights_readiness()
    return {
        "gemini_ready": gemini_ready,
        "gemini_key_configured": gemini_key_configured,
        "youtube_ready": youtube_ready,
        "bg_music_ready": bg_music_ready,
        "github_cloud_ready": github_cloud_ready,
        "rights_ready": rights["ready"],
        "rights_reasons": rights["reasons"],
        "canva_ready": canva["auth_configured"],
        "canva_api_ready": canva["api_ready"],
        "canva_links": canva["brand_links"],
        "ai_media": ai_media,
    }


def _quota_block_detail(readiness: dict) -> str:
    """Human Hebrew explanation of exactly why the Gemini route is blocked."""
    labels = {"text": "טקסט (Gemini)", "image": "תמונות", "tts": "קריינות (Gemini TTS)"}
    quota = (readiness.get("ai_media") or {}).get("quota_status") or {}
    parts = []
    for key, label in labels.items():
        status = quota.get(key) or {}
        if not status.get("verified"):
            reasons = "; ".join(status.get("reasons") or ["לא אומתה מכסה חינמית עדכנית"])
            parts.append(f"{label}: {reasons}")
    detail = "הפקת Gemini חסומה — לא אומתה מכסה חינמית בעלות $0. "
    if parts:
        detail += " | ".join(parts) + ". "
    detail += "אפשר להפיק מיד במסלול המקומי החינמי (תסריט מוכן + Piper) בלי Gemini."
    return detail


class GenerateRequest(BaseModel):
    topic: str = Field(..., min_length=2, max_length=260, description="נושא הסרטון")
    target_age: str = Field(default="4-6", min_length=1, max_length=30, description="גיל יעד")
    duration_minutes: int = Field(default=4, ge=1, le=5, description="אורך הסרטון בדקות (1-5)")
    voice: Literal[
        "Sulafat",
        "Vindemiatrix",
        "Achird",
        "Leda",
        "he-IL-HilaNeural",
        "he-IL-AvriNeural",
    ] = Field(
        default="Sulafat",
        description="קול קריינות בעברית (Gemini 3.8 TTS)",
    )
    privacy_status: Literal["private", "unlisted", "public"] = Field(
        default="private",
        description="סטטוס פרסום ביוטיוב",
    )
    auto_upload: bool = Field(default=False, description="האם להעלות אוטומטית ליוטיוב")
    series_character_lock: bool = Field(
        default=True,
        description="נעילת הדמות המקורית הקבועה של עולם הקטנטנים",
    )
    animation_mode: Literal["cartoon_tv", "puppet_2d", "storybook"] = Field(
        default="storybook",
        description="סגנון אנימציה ($0): סדרה מצוירת 2D חיה עם דיאלוגים, דמות מונפשת בשכבות, או ספר איורים חי",
    )
    cinematic_motion: bool = Field(default=True, description="תנועה קולנועית ומעברי תמונה רציפים")
    show_subtitles: bool = Field(
        default=False,
        description="האם לצרוב כתוביות בעברית על הסרטון (כבוי = מראה טלוויזיוני נקי)",
    )
    use_canva_thumbnail: bool = Field(
        default=True,
        description="הפקת Thumbnail אוטומטית דרך תבנית Canva כאשר Canva Connect API מוגדר",
    )
    studio_mastering: bool = Field(
        default=True,
        description="מאסטרינג אולפן אוטומטי ב-FFmpeg ($0): גריידינג צבע חמים + נרמול אודיו -14 LUFS ליוטיוב",
    )
    studio_tts_quality: bool = Field(
        default=False,
        description="העדפת Gemini 3.8 Flash TTS לדיבוב אולפן עשיר יותר (עם Fallback אוטומטי)",
    )
    use_lyria_music: bool = Field(
        default=False,
        description="חסום קבוע במסלול $0: Lyria בתשלום בלבד ולא תופעל",
    )
    use_omni_hero_shots: bool = Field(
        default=False,
        description="חסום קבוע במסלול $0: Gemini Omni בתשלום בלבד ולא יופעל; וידאו דרך Kaggle בלבד",
    )
    storyboard_override: Optional[Storyboard] = Field(
        default=None,
        description="תסריט ערוך מראש שאושר בסטודיו לפני רינדור",
    )


class SuggestEpisodesRequest(BaseModel):
    existing_titles: list[str] = Field(default_factory=list)
    count: int = Field(default=5, ge=3, le=6)


def _update_job(job_id: str, **updates) -> None:
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if not job:
            return
        job.update(updates)
        job["updated_at"] = _now_24h()
        job["last_activity_ts"] = time.time()
        snapshot = dict(job)
    _persist_job_snapshot(snapshot)


def _persist_automation_job_state(job_id: str, status: str, error: str | None = None) -> None:
    if not os.getenv("DATABASE_URL", "").strip():
        return
    try:
        automation_store.update_by_job_id(job_id, status=status, error=error)
    except Exception:
        logger.exception("Could not persist scheduled automation status for job %s", job_id)


def _append_log(job_id: str, message: str) -> None:
    entry = f"[{_now_24h()}] {message}"
    snapshot = None
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if not job:
            return
        logs: list[str] = job.setdefault("logs", [])
        if not logs or logs[-1] != entry:
            logs.append(entry)
            if len(logs) > 60:
                del logs[:-60]
            snapshot = dict(job)
    if snapshot is not None:
        _persist_job_snapshot(snapshot)


def _run_job_worker(job_id: str, payload: GenerateRequest) -> None:
    _update_job(job_id, status="running", progress=2, message="מתחיל תהליך הפקה...")
    _append_log(job_id, f"התחלת ריצה עבור הנושא: {payload.topic}")

    def on_progress(pct: int, message: str, extra: Optional[dict]) -> None:
        update_fields: dict = {"progress": pct, "message": message}
        if extra:
            for key in ("youtube_title", "scene_count", "current_scene", "total_scenes"):
                if key in extra:
                    update_fields[key] = extra[key]
        _update_job(job_id, **update_fields)
        _append_log(job_id, message)

    try:
        result = run_video_pipeline(
            job_id=job_id,
            topic=payload.topic,
            target_age=payload.target_age,
            duration_minutes=payload.duration_minutes,
            voice=payload.voice,
            privacy_status=payload.privacy_status,
            auto_upload=payload.auto_upload,
            series_character_lock=payload.series_character_lock,
            animation_mode=payload.animation_mode,
            cinematic_motion=payload.cinematic_motion,
            show_subtitles=payload.show_subtitles,
            use_canva_thumbnail=payload.use_canva_thumbnail,
            studio_mastering=payload.studio_mastering,
            studio_tts_quality=payload.studio_tts_quality if payload.studio_tts_quality else None,
            use_lyria_music=False,
            use_omni_hero_shots=False,
            progress_callback=on_progress,
            storyboard_override=payload.storyboard_override,
            on_complete_before_cleanup=lambda video_path, _storyboard: _preserve_generated_video(job_id, video_path),
        )
        blocked_reason = result.get("upload_blocked_reason")
        final_message = (
            "הסרטון נוצר להורדה בלבד (ההעלאה ליוטיוב נחסמה)."
            if blocked_reason
            else "התהליך הושלם בהצלחה!"
        )
        _update_job(
            job_id,
            status="completed",
            progress=100,
            message=final_message,
            result=result,
            error=None,
        )
        _append_log(job_id, blocked_reason or "הסתיים בהצלחה וקבצים זמניים נוקו.")
        if blocked_reason:
            _persist_automation_job_state(job_id, "deferred", error=blocked_reason)
        else:
            _persist_automation_job_state(job_id, "completed")
    except Exception as exc:
        logger.exception("Job %s failed", job_id)
        err_text = str(exc)
        _update_job(
            job_id,
            status="failed",
            message="התהליך הופסק עקב שגיאה.",
            error=err_text,
        )
        _append_log(job_id, f"שגיאה: {err_text}")
        _persist_automation_job_state(job_id, "failed", error=err_text)


def _run_local_job_worker(job_id: str, payload: GenerateRequest) -> None:
    """Free local production: prepared script + Piper + FFmpeg, no Gemini."""
    _update_job(job_id, status="running", progress=2, message="מתחיל הפקה מקומית חינמית...")
    _append_log(job_id, "הפקה מקומית ($0): תסריט מוכן + קריינות Piper + FFmpeg, בלי Gemini.")

    def on_progress(pct: int, message: str, extra: Optional[dict]) -> None:
        update_fields: dict = {"progress": pct, "message": message}
        if extra:
            for key in ("youtube_title", "scene_count", "current_scene", "total_scenes"):
                if key in extra:
                    update_fields[key] = extra[key]
        _update_job(job_id, **update_fields)
        _append_log(job_id, message)

    try:
        result = run_local_episode(
            job_id=job_id,
            storyboard_override=payload.storyboard_override,
            show_subtitles=True,
            progress_callback=on_progress,
            on_complete_before_cleanup=lambda video_path, _sb: _preserve_generated_video(job_id, video_path),
        )
        _update_job(job_id, status="completed", progress=100,
                    message="הפרק המקומי מוכן להורדה!", result=result, error=None)
        _append_log(job_id, "ההפקה המקומית הסתיימה בהצלחה.")
        _persist_automation_job_state(job_id, "completed")
    except Exception as exc:
        logger.exception("Local job %s failed", job_id)
        _update_job(job_id, status="failed", message="ההפקה המקומית הופסקה עקב שגיאה.", error=str(exc))
        _append_log(job_id, f"שגיאה: {exc}")
        _persist_automation_job_state(job_id, "failed", error=str(exc))


def _run_kit_worker(job_id: str, payload: GenerateRequest) -> None:
    _update_job(job_id, status="running", progress=2, message="מתחיל יצירת ערכת הנפשה...")
    _append_log(job_id, f"התחלת יצירת ערכת הנפשה עבור: {payload.topic}")

    def on_progress(pct: int, message: str, extra: Optional[dict]) -> None:
        update_fields: dict = {"progress": pct, "message": message}
        if extra:
            for key in ("youtube_title", "scene_count", "current_scene", "total_scenes"):
                if key in extra:
                    update_fields[key] = extra[key]
        _update_job(job_id, **update_fields)
        _append_log(job_id, message)

    try:
        result = run_animation_kit_pipeline(
            job_id=job_id,
            topic=payload.topic,
            target_age=payload.target_age,
            duration_minutes=payload.duration_minutes,
            voice=payload.voice,
            series_character_lock=payload.series_character_lock,
            progress_callback=on_progress,
            on_kit_ready_before_cleanup=lambda wd, zp, mf: _preserve_animation_kit(job_id, wd, zp, mf),
        )
        _update_job(
            job_id,
            status="completed",
            progress=100,
            message="ערכת ההנפשה מוכנה! הורד את ה-ZIP, הנפש סצנות והעלה קליפים להרכבה.",
            result=result,
            error=None,
        )
        _append_log(job_id, "ערכת ההנפשה נשמרה והקבצים הזמניים נוקו.")
    except Exception as exc:
        logger.exception("Animation kit job %s failed", job_id)
        err_text = str(exc)
        _update_job(
            job_id,
            status="failed",
            message="יצירת ערכת ההנפשה הופסקה עקב שגיאה.",
            error=err_text,
        )
        _append_log(job_id, f"שגיאה: {err_text}")


def _run_assembly_worker(
    job_id: str,
    kit_dir: Path,
    animated_clips: dict[int, Path],
    privacy_status: str,
    auto_upload: bool,
) -> None:
    _update_job(job_id, status="running", progress=4, message="מתחיל הרכבת סרטון מונפש...")
    _append_log(job_id, f"מרכיב סרטון עם {len(animated_clips)} קליפים מונפשים...")

    def on_progress(pct: int, message: str, extra: Optional[dict]) -> None:
        update_fields: dict = {"progress": pct, "message": message}
        if extra:
            for key in ("current_scene", "total_scenes"):
                if key in extra:
                    update_fields[key] = extra[key]
        _update_job(job_id, **update_fields)
        _append_log(job_id, message)

    try:
        result = assemble_video_from_kit(
            job_id=job_id,
            kit_dir=kit_dir,
            animated_clips=animated_clips,
            privacy_status=privacy_status,
            auto_upload=auto_upload,
            progress_callback=on_progress,
            on_complete_before_cleanup=lambda video_path, _sb: _preserve_generated_video(job_id, video_path),
        )
        blocked_reason = result.get("upload_blocked_reason")
        final_msg = (
            "הסרטון המונפש נוצר להורדה בלבד (ההעלאה ליוטיוב נחסמה)."
            if blocked_reason
            else "הסרטון המונפש הורכב בהצלחה!"
        )
        _update_job(
            job_id,
            status="completed",
            progress=100,
            message=final_msg,
            result=result,
            error=None,
        )
        _append_log(job_id, blocked_reason or "ההרכבה הושלמה והקבצים הזמניים נוקו.")
    except Exception as exc:
        logger.exception("Assembly job %s failed", job_id)
        err_text = str(exc)
        _update_job(
            job_id,
            status="failed",
            message="הרכבת הסרטון הופסקה עקב שגיאה.",
            error=err_text,
        )
        _append_log(job_id, f"שגיאה: {err_text}")


@app.get("/", response_class=HTMLResponse, dependencies=[Depends(require_studio_auth)])
async def index(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "env": _env_readiness(),
            "voices": ALLOWED_VOICES,
            "server_time": _now_24h(),
            "series_name": SERIES_NAME_HE,
            "series_tagline": SERIES_TAGLINE_HE,
            "launch_episodes": LAUNCH_EPISODES,
        },
    )


@app.get("/api/episodes", dependencies=[Depends(require_studio_auth)])
async def get_launch_episodes():
    return {
        "series_name": SERIES_NAME_HE,
        "series_tagline": SERIES_TAGLINE_HE,
        "episodes": LAUNCH_EPISODES,
    }


@app.post("/api/suggest-episodes", dependencies=[Depends(require_studio_auth)])
async def suggest_episodes_endpoint(payload: SuggestEpisodesRequest):
    episodes, source = suggest_new_episodes(
        count=payload.count,
        existing_titles=payload.existing_titles,
    )
    return {
        "episodes": episodes,
        "source": source,
        "generated_at": _now_24h(),
    }


@app.get("/health")
async def health():
    # Public, low-information health check for Render; never disclose secret readiness.
    return {"status": "ok", "time": _now_24h()}


@app.get("/health/details", dependencies=[Depends(require_studio_auth)])
async def health_details():
    """Authenticated deployment check: binaries and job counts, no secrets."""
    import shutil as _shutil

    checks = {
        "ffmpeg": bool(_shutil.which("ffmpeg")),
        "ffprobe": bool(_shutil.which("ffprobe")),
        "node": bool(_shutil.which("node")),
        "hyperframes": bool(_shutil.which("hyperframes")),
        "chromium": bool(_shutil.which("chromium") or _shutil.which("chromium-browser")),
    }
    with _JOBS_LOCK:
        jobs = list(_JOBS.values())
    by_status: dict[str, int] = {}
    for job in jobs:
        status = str(job.get("status", "unknown"))
        by_status[status] = by_status.get(status, 0) + 1
    degraded = [name for name, ok in checks.items() if not ok]
    if degraded:
        logger.warning("health/details degraded, missing binaries: %s", ", ".join(degraded))
    return {
        "status": "ok" if not degraded else "degraded",
        "time": _now_24h(),
        "binaries": checks,
        "jobs_by_status": by_status,
        "job_store": _JOB_STORE.describe(),
    }


@app.post("/api/automation/tick")
async def automation_tick(request: Request):
    """Authenticated scheduled entry point; idempotent once per UTC day."""
    configured_token = os.getenv("AUTOMATION_WEBHOOK_TOKEN", "").strip()
    if not configured_token:
        raise HTTPException(status_code=503, detail="Automation webhook token is not configured.")
    supplied = request.headers.get("authorization", "")
    if not secrets.compare_digest(supplied, f"Bearer {configured_token}"):
        raise HTTPException(status_code=401, detail="Unauthorized automation request.")
    if os.getenv("AUTOMATION_ENABLED", "false").strip().lower() != "true":
        raise HTTPException(status_code=503, detail="Scheduled automation is disabled.")
    if not os.getenv("DATABASE_URL", "").strip():
        raise HTTPException(status_code=503, detail="Persistent automation database is not configured.")

    run_date = datetime.now(timezone.utc).date()
    try:
        automation_store.ensure_schema()
        existing_titles = automation_store.get_recent_titles(limit=100)
        existing_titles.extend(item["title"] for item in LAUNCH_EPISODES)
        ideas, source = suggest_new_episodes(count=3, existing_titles=existing_titles)
        if not ideas:
            raise RuntimeError("No episode idea was returned.")
        idea = ideas[0]
        created = automation_store.record_scheduled_run(
            run_date=run_date,
            title=idea["title"],
            topic=idea["topic"],
            source=source,
        )
        if not created:
            return {"status": "already_scheduled", "run_date": run_date.isoformat()}

        readiness = _env_readiness()
        rights = publication_rights_readiness()
        upload_requested = os.getenv("AUTO_UPLOAD_ENABLED", "false").strip().lower() == "true"
        auto_upload = False
        requested_privacy = os.getenv("AUTO_UPLOAD_PRIVACY_STATUS", "private").strip().lower()
        if requested_privacy not in {"private", "unlisted", "public"}:
            requested_privacy = "private"
        if upload_requested and not readiness["youtube_ready"]:
            reason = "הפקה אוטומטית נדחתה: חסרים פרטי OAuth ייעודיים של פרויקט mfk110."
            automation_store.update_by_date(run_date, status="deferred", error=reason)
            return JSONResponse(
                status_code=202,
                content={"status": "deferred", "run_date": run_date.isoformat(), "reason": reason},
            )
        if upload_requested and not rights["ready"]:
            reason = "הפקה אוטומטית נדחתה: קובץ זכויות היוצרים אינו מאושר או חסרות ראיות רישוי."
            automation_store.update_by_date(run_date, status="deferred", error=reason)
            return JSONResponse(
                status_code=202,
                content={"status": "deferred", "run_date": run_date.isoformat(), "reason": reason},
            )
        if upload_requested:
            auto_upload = True
        else:
            requested_privacy = "private"

        payload = GenerateRequest(
            topic=idea["topic"],
            target_age=idea.get("target_age", "4-6"),
            duration_minutes=int(idea.get("duration_minutes", 4)),
            voice=idea.get("voice", "Sulafat"),
            privacy_status=requested_privacy,
            auto_upload=auto_upload,
            series_character_lock=True,
        )
        try:
            queued = await start_generation(payload)
        except HTTPException as exc:
            automation_store.update_by_date(run_date, status="deferred", error=str(exc.detail))
            return JSONResponse(
                status_code=202,
                content={"status": "deferred", "run_date": run_date.isoformat(), "reason": str(exc.detail)},
            )
        automation_store.attach_job(run_date, queued["job_id"], auto_upload=auto_upload)
        return JSONResponse(
            status_code=202,
            content={
                "status": "queued",
                "run_date": run_date.isoformat(),
                "job_id": queued["job_id"],
                "title": idea["title"],
                "source": source,
                "auto_upload": auto_upload,
                "privacy_status": requested_privacy,
            },
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Scheduled automation tick failed")
        try:
            automation_store.update_by_date(run_date, status="failed", error=type(exc).__name__)
        except Exception:
            logger.exception("Could not persist scheduled automation failure")
        raise HTTPException(status_code=503, detail="Scheduled automation could not be started.")


@app.get("/api/automation/status", dependencies=[Depends(require_studio_auth)])
async def automation_status():
    enabled = os.getenv("AUTOMATION_ENABLED", "false").strip().lower() == "true"
    configured = bool(os.getenv("DATABASE_URL", "").strip()) and bool(os.getenv("AUTOMATION_WEBHOOK_TOKEN", "").strip())
    runs = []
    database_connected = False
    if configured:
        try:
            automation_store.ensure_schema()
            runs = automation_store.list_recent_runs(limit=10)
            database_connected = True
        except Exception:
            logger.exception("Could not read automation status")
    return {
        "enabled": enabled,
        "database_configured": bool(os.getenv("DATABASE_URL", "").strip()),
        "database_connected": database_connected,
        "webhook_configured": bool(os.getenv("AUTOMATION_WEBHOOK_TOKEN", "").strip()),
        "runs": runs,
    }


@app.get("/api/publication-readiness", dependencies=[Depends(require_studio_auth)])
async def publication_readiness():
    return publication_rights_readiness()


@app.get("/api/youtube-status", dependencies=[Depends(require_studio_auth)])
async def youtube_status():
    """Verify OAuth refresh-token validity without starting a paid generation or upload."""
    try:
        check_youtube_oauth()
    except Exception as exc:
        error_text = str(exc).lower()
        if "invalid_grant" in error_text:
            message = "אסימון YouTube של פרויקט ההעלאה פג או בוטל. יש להפיק YOUTUBE_UPLOAD_REFRESH_TOKEN חדש."
        elif "invalid_client" in error_text:
            message = "פרטי OAuth של פרויקט ההעלאה אינם תקינים. יש לבדוק את משתני YOUTUBE_UPLOAD_CLIENT_ID ו-YOUTUBE_UPLOAD_CLIENT_SECRET."
        elif "חסרים משתני סביבה" in error_text:
            message = "חסרים משתני OAuth של פרויקט ההעלאה mfk110 ב-Render."
        else:
            message = "אימות YouTube OAuth נכשל. יש לבדוק את הגדרות OAuth ואת הרשאות YouTube Data API."
        logger.warning("YouTube OAuth preflight failed (%s)", type(exc).__name__)
        return {"connected": False, "message": message}
    return {"connected": True, "message": "YouTube OAuth תקין: רענון אסימון הגישה הצליח."}


class DispatchGithubRequest(GenerateRequest):
    github_engine: Literal["remotion", "cartoon"] = Field(
        default="remotion",
        description="איזה workflow לשגר ב-GitHub Actions: remotion (4 Jobs מקבילים) או cartoon (2D + Short 9:16)",
    )
    render_mode: Literal["preview", "production"] = Field(
        default="production",
        description="איכות רינדור במנוע Remotion (preview=720p@15fps, production=1080p@30fps)",
    )


@app.post("/api/github/dispatch-episode", dependencies=[Depends(require_studio_auth)])
async def dispatch_github_episode(payload: DispatchGithubRequest):
    """Trigger either the Remotion parallel Matrix workflow or the 4-vCPU 2D cartoon workflow."""
    import requests as _requests

    repo = os.getenv("GITHUB_REPO", "mv89-heb/kids-youtube-studio").strip() or "mv89-heb/kids-youtube-studio"
    is_remotion = payload.github_engine == "remotion"
    workflow_file = "produce-remotion-episode.yml" if is_remotion else "produce-cartoon-episode.yml"
    actions_url = f"https://github.com/{repo}/actions/workflows/{workflow_file}"
    token = os.getenv("GITHUB_ACTIONS_TOKEN", "").strip()
    if not token:
        return {
            "dispatched": False,
            "configured": False,
            "actions_url": actions_url,
            "message": "להפעלה אוטומטית בלחיצה מהסטודיו יש להגדיר GITHUB_ACTIONS_TOKEN ב-Render, או להפעיל ידנית ישירות מ-GitHub Actions.",
        }

    if is_remotion:
        scenes_map = {1: "4", 2: "8", 3: "12", 4: "16", 5: "16"}
        inputs = {
            "topic": payload.topic,
            "scenes": scenes_map.get(int(payload.duration_minutes), "8"),
            "render_mode": payload.render_mode,
            "show_subtitles": "true" if payload.show_subtitles else "false",
            "studio_mastering": "true" if payload.studio_mastering else "false",
            "studio_tts_quality": "true" if payload.studio_tts_quality else "false",
            "use_lyria_music": "false",
        }
        ok_msg = f"הפקת Remotion ({payload.render_mode}, 4 Jobs מקבילים) שוגרה בהצלחה ל-GitHub Actions! הקבצים יחכו ב-Artifacts ל-14 יום."
    else:
        inputs = {
            "topic": payload.topic,
            "duration_minutes": str(max(1, min(5, int(payload.duration_minutes)))),
            "target_age": payload.target_age if payload.target_age in ("3-5", "4-6", "5-8") else "4-6",
            "voice": normalize_voice(payload.voice),
            "show_subtitles": "true" if payload.show_subtitles else "false",
            "studio_mastering": "true" if payload.studio_mastering else "false",
            "studio_tts_quality": "true" if payload.studio_tts_quality else "false",
            "use_lyria_music": "false",
            "use_omni_hero_shots": "false",
            "auto_upload": "true" if payload.auto_upload else "false",
        }
        ok_msg = "הפקת 2D מהירה (4 vCPU, 24fps + Short 9:16 + Thumbnail) שוגרה בהצלחה ל-GitHub Actions!"

    try:
        require_free_quota("GITHUB_ACTIONS", "github-hosted-runners")
    except ProviderExecutionBlocked as exc:
        raise HTTPException(status_code=503, detail=str(exc))

    body = {"ref": "main", "inputs": inputs}
    try:
        resp = _requests.post(
            f"https://api.github.com/repos/{repo}/actions/workflows/{workflow_file}/dispatches",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            json=body,
            timeout=20,
        )
        if resp.status_code not in (200, 201, 204):
            raise HTTPException(
                status_code=502,
                detail=f"GitHub Actions החזיר שגיאה ({resp.status_code}): {resp.text[:240]}",
            )
        return {
            "dispatched": True,
            "configured": True,
            "engine": payload.github_engine,
            "workflow_file": workflow_file,
            "dispatched_at": datetime.now(timezone.utc).isoformat(),
            "actions_url": actions_url,
            "message": ok_msg,
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("GitHub workflow dispatch failed")
        raise HTTPException(status_code=502, detail=f"שגיאה בחיבור ל-GitHub Actions: {exc}")


@app.get("/api/github/runs", dependencies=[Depends(require_studio_auth)])
async def list_github_runs(limit: int = 10):
    """List all active and recent episode runs across both Remotion and 2D Cartoon GitHub workflows."""
    from concurrent.futures import ThreadPoolExecutor
    import requests as _requests

    repo = os.getenv("GITHUB_REPO", "mv89-heb/kids-youtube-studio").strip() or "mv89-heb/kids-youtube-studio"
    actions_url = f"https://github.com/{repo}/actions"
    token = os.getenv("GITHUB_ACTIONS_TOKEN", "").strip()
    if not token:
        return {
            "configured": False,
            "repo": repo,
            "actions_url": actions_url,
            "active_count": 0,
            "runs": [],
        }

    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    try:
        resp = _requests.get(
            f"https://api.github.com/repos/{repo}/actions/runs?per_page=25",
            headers=headers,
            timeout=15,
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"שגיאה בחיבור ל-GitHub Actions: {exc}")
    if resp.status_code != 200:
        raise HTTPException(status_code=502, detail=f"שגיאה בקריאת ריצות GitHub ({resp.status_code}).")

    allowed_suffixes = ("produce-remotion-episode.yml", "produce-cartoon-episode.yml")
    raw_runs = [
        r for r in (resp.json().get("workflow_runs") or [])
        if str(r.get("path") or "").endswith(allowed_suffixes)
    ][: max(1, min(15, int(limit)))]

    def _enrich_run(run: dict) -> dict:
        run_id = run["id"]
        path = str(run.get("path") or "")
        is_remotion = path.endswith("produce-remotion-episode.yml")
        workflow_file = "produce-remotion-episode.yml" if is_remotion else "produce-cartoon-episode.yml"
        gh_status = run.get("status") or "queued"
        conclusion = run.get("conclusion")
        html_url = run.get("html_url") or f"https://github.com/{repo}/actions/runs/{run_id}"

        progress = 100 if (gh_status == "completed" and conclusion == "success") else (8 if gh_status != "in_progress" else 20)
        current_step = ""
        jobs_summary = ""
        artifact_download_url = None
        artifact_name = None
        artifact_size_mb = None

        if gh_status in ("queued", "in_progress", "waiting"):
            try:
                j_resp = _requests.get(
                    f"https://api.github.com/repos/{repo}/actions/runs/{run_id}/jobs",
                    headers=headers,
                    timeout=10,
                )
                if j_resp.status_code == 200:
                    jobs = j_resp.json().get("jobs") or []
                    total_steps = 0
                    done_steps = 0
                    active_steps = []
                    done_jobs = sum(1 for jb in jobs if jb.get("status") == "completed")
                    for jb in jobs:
                        for st in jb.get("steps") or []:
                            total_steps += 1
                            if st.get("status") == "completed":
                                done_steps += 1
                            elif st.get("status") == "in_progress":
                                active_steps.append(str(st.get("name") or ""))
                    if total_steps > 0:
                        progress = max(12, min(95, int((done_steps / total_steps) * 85) + 10))
                    current_step = active_steps[0] if active_steps else ("ממתין לשרת..." if gh_status != "in_progress" else "מעבד...")
                    if len(jobs) > 1:
                        jobs_summary = f"{done_jobs}/{len(jobs)} Jobs"
            except Exception:
                pass
        elif gh_status == "completed" and conclusion == "success":
            try:
                a_resp = _requests.get(
                    f"https://api.github.com/repos/{repo}/actions/runs/{run_id}/artifacts",
                    headers=headers,
                    timeout=10,
                )
                if a_resp.status_code == 200:
                    artifacts = [
                        a for a in (a_resp.json().get("artifacts") or [])
                        if not a.get("expired") and not str(a.get("name", "")).startswith(("remotion-prepared-", "remotion-chunk-"))
                    ]
                    if artifacts:
                        art = artifacts[0]
                        artifact_download_url = f"/api/github/download-artifact/{art['id']}"
                        artifact_name = art.get("name")
                        artifact_size_mb = round((art.get("size_in_bytes") or 0) / (1024 * 1024), 2)
            except Exception:
                pass

        if gh_status == "completed":
            studio_status = "completed" if conclusion == "success" else ("cancelled" if conclusion == "cancelled" else "failed")
        elif gh_status == "in_progress":
            studio_status = "running"
        else:
            studio_status = "queued"

        return {
            "run_id": run_id,
            "run_number": run.get("run_number"),
            "engine": "remotion" if is_remotion else "cartoon",
            "engine_label": "🚀 Remotion 1080p" if is_remotion else "⚡ 2D Cartoon 24fps",
            "workflow_file": workflow_file,
            "title": run.get("display_title") or ("הפקת Remotion" if is_remotion else "הפקת 2D"),
            "status": studio_status,
            "conclusion": conclusion,
            "progress": progress,
            "current_step": current_step,
            "jobs_summary": jobs_summary,
            "created_at": run.get("created_at") or "",
            "updated_at": run.get("updated_at") or "",
            "html_url": html_url,
            "artifact_download_url": artifact_download_url,
            "artifact_name": artifact_name,
            "artifact_size_mb": artifact_size_mb,
        }

    with ThreadPoolExecutor(max_workers=4) as pool:
        enriched = list(pool.map(_enrich_run, raw_runs))

    active_count = sum(1 for r in enriched if r["status"] in ("queued", "running"))
    return {
        "configured": True,
        "repo": repo,
        "actions_url": actions_url,
        "active_count": active_count,
        "updated_at": _now_24h(),
        "runs": enriched,
    }


@app.post("/api/github/cancel-run/{run_id}", dependencies=[Depends(require_studio_auth)])
async def cancel_github_run(run_id: int):
    """Cancel an active GitHub Actions workflow run directly from the Studio."""
    import requests as _requests

    token = os.getenv("GITHUB_ACTIONS_TOKEN", "").strip()
    if not token:
        raise HTTPException(status_code=503, detail="GITHUB_ACTIONS_TOKEN אינו מוגדר ב-Render.")
    repo = os.getenv("GITHUB_REPO", "mv89-heb/kids-youtube-studio").strip() or "mv89-heb/kids-youtube-studio"

    resp = _requests.post(
        f"https://api.github.com/repos/{repo}/actions/runs/{run_id}/cancel",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        timeout=15,
    )
    if resp.status_code not in (200, 202, 204):
        raise HTTPException(status_code=502, detail=f"לא ניתן לבטל את הריצה ({resp.status_code}).")
    return {"cancelled": True, "run_id": run_id, "message": f"נשלחה בקשת ביטול לריצה #{run_id}."}


@app.get("/api/github/run-status", dependencies=[Depends(require_studio_auth)])
async def github_run_status(workflow_file: str, since: str = "", run_id: int | None = None):
    """Poll a specific or latest GitHub Actions run for a workflow and return live progress + artifact download URL."""
    import requests as _requests

    allowed_workflows = {"produce-remotion-episode.yml", "produce-cartoon-episode.yml"}
    if workflow_file not in allowed_workflows:
        raise HTTPException(status_code=400, detail="workflow לא נתמך.")

    token = os.getenv("GITHUB_ACTIONS_TOKEN", "").strip()
    if not token:
        raise HTTPException(status_code=503, detail="GITHUB_ACTIONS_TOKEN אינו מוגדר ב-Render.")

    repo = os.getenv("GITHUB_REPO", "mv89-heb/kids-youtube-studio").strip() or "mv89-heb/kids-youtube-studio"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    target_run = None
    if run_id is not None:
        one_resp = _requests.get(
            f"https://api.github.com/repos/{repo}/actions/runs/{run_id}",
            headers=headers,
            timeout=15,
        )
        if one_resp.status_code == 200:
            target_run = one_resp.json()
    if target_run is None:
        runs_resp = _requests.get(
            f"https://api.github.com/repos/{repo}/actions/workflows/{workflow_file}/runs?event=workflow_dispatch&per_page=5",
            headers=headers,
            timeout=15,
        )
        if runs_resp.status_code != 200:
            raise HTTPException(status_code=502, detail=f"שגיאה בקריאת ריצות GitHub ({runs_resp.status_code}).")

        runs = runs_resp.json().get("workflow_runs") or []
        for run in runs:
            created = run.get("created_at") or ""
            if not since or created >= since[:19]:
                target_run = run
                break
        if target_run is None and runs:
            target_run = runs[0]

    if target_run is None:
        return {
            "found": False,
            "status": "queued",
            "progress": 5,
            "message": "ממתין ש-GitHub Actions יפתח את הריצה...",
            "logs": [f"[{_now_24h()}] ממתין להקצאת שרת ב-GitHub Actions..."],
        }

    run_id = target_run["id"]
    gh_status = target_run.get("status") or "queued"  # queued | in_progress | completed
    conclusion = target_run.get("conclusion")  # success | failure | cancelled | None
    html_url = target_run.get("html_url") or f"https://github.com/{repo}/actions/runs/{run_id}"

    # Fetch jobs to compute realistic live percentage & step logs
    jobs_resp = _requests.get(
        f"https://api.github.com/repos/{repo}/actions/runs/{run_id}/jobs",
        headers=headers,
        timeout=15,
    )
    jobs = (jobs_resp.json().get("jobs") or []) if jobs_resp.status_code == 200 else []
    total_steps = 0
    done_steps = 0
    logs: list[str] = []
    for jb in jobs:
        j_name = jb.get("name") or "Job"
        j_st = jb.get("status") or ""
        logs.append(f"• {j_name}: {j_st}" + (f" ({jb.get('conclusion')})" if jb.get("conclusion") else ""))
        for st in jb.get("steps") or []:
            total_steps += 1
            if st.get("status") == "completed":
                done_steps += 1
            elif st.get("status") == "in_progress":
                logs.append(f"  ↳ פעיל כעת: {st.get('name')}")

    if gh_status == "completed":
        studio_status = "completed" if conclusion == "success" else "failed"
        pct = 100 if studio_status == "completed" else max(10, int((done_steps / max(1, total_steps)) * 95))
    elif gh_status == "in_progress":
        studio_status = "running"
        pct = max(12, min(95, int((done_steps / max(1, total_steps)) * 90) + 10))
    else:
        studio_status = "queued"
        pct = 8

    artifact_download_url = None
    artifact_name = None
    artifact_size_mb = None
    if studio_status == "completed":
        art_resp = _requests.get(
            f"https://api.github.com/repos/{repo}/actions/runs/{run_id}/artifacts",
            headers=headers,
            timeout=15,
        )
        if art_resp.status_code == 200:
            artifacts = [
                a for a in (art_resp.json().get("artifacts") or [])
                if not a.get("expired") and not str(a.get("name", "")).startswith(("remotion-prepared-", "remotion-chunk-"))
            ]
            if artifacts:
                art = artifacts[0]
                artifact_download_url = f"/api/github/download-artifact/{art['id']}"
                artifact_name = art.get("name")
                artifact_size_mb = round((art.get("size_in_bytes") or 0) / (1024 * 1024), 2)

    msg = (
        "ההפקה ב-GitHub Actions הושלמה בהצלחה! חבילת הפרק מוכנה להורדה."
        if studio_status == "completed"
        else (
            f"ההפקה ב-GitHub Actions נכשלה ({conclusion or 'error'})."
            if studio_status == "failed"
            else f"מרנדר ב-GitHub Actions ({done_steps}/{max(1, total_steps)} שלבים)..."
        )
    )

    return {
        "found": True,
        "job_id": f"gh-{run_id}",
        "run_id": run_id,
        "status": studio_status,
        "conclusion": conclusion,
        "progress": pct,
        "message": msg,
        "updated_at": _now_24h(),
        "logs": logs or [f"[{_now_24h()}] {msg}"],
        "actions_url": html_url,
        "error": None if studio_status != "failed" else f"הריצה ב-GitHub הסתיימה בסטטוס {conclusion}. בדוק את הלוגים בקישור.",
        "result": (
            {
                "mode": "github_actions",
                "youtube_title": target_run.get("display_title") or "פרק מוכן מ-GitHub Actions",
                "artifact_download_url": artifact_download_url,
                "artifact_name": artifact_name,
                "file_size_mb": artifact_size_mb,
                "actions_url": html_url,
            }
            if studio_status == "completed"
            else None
        ),
    }


@app.get("/api/github/download-artifact/{artifact_id}", dependencies=[Depends(require_studio_auth)])
async def download_github_artifact(artifact_id: int):
    """Stream a finished GitHub Actions episode artifact ZIP straight to the user's browser."""
    import requests as _requests

    token = os.getenv("GITHUB_ACTIONS_TOKEN", "").strip()
    if not token:
        raise HTTPException(status_code=503, detail="GITHUB_ACTIONS_TOKEN אינו מוגדר ב-Render.")
    repo = os.getenv("GITHUB_REPO", "mv89-heb/kids-youtube-studio").strip() or "mv89-heb/kids-youtube-studio"

    upstream = _requests.get(
        f"https://api.github.com/repos/{repo}/actions/artifacts/{artifact_id}/zip",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        stream=True,
        timeout=60,
    )
    if upstream.status_code != 200:
        upstream.close()
        raise HTTPException(status_code=502, detail=f"לא ניתן להוריד את ה-Artifact מ-GitHub ({upstream.status_code}).")

    def _stream():
        try:
            for chunk in upstream.iter_content(chunk_size=131072):
                if chunk:
                    yield chunk
        finally:
            upstream.close()

    return StreamingResponse(
        _stream(),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="kids-youtube-studio-episode-{artifact_id}.zip"',
        },
    )


@app.post("/api/preview-storyboard", dependencies=[Depends(require_studio_auth)])
async def preview_storyboard(payload: GenerateRequest):
    """Generate an editable Hebrew storyboard preview before committing to full rendering."""
    import asyncio

    readiness = _env_readiness()
    if not readiness["gemini_key_configured"]:
        raise HTTPException(status_code=503, detail="מפתח Gemini חסר. יש להגדיר GEMINI_API_KEY ב-Render.")
    if not readiness["gemini_ready"]:
        raise HTTPException(status_code=503, detail=_quota_block_detail(readiness))
    use_cartoon_tv = payload.animation_mode == "cartoon_tv"
    use_bg_only = use_cartoon_tv or payload.animation_mode == "puppet_2d"
    try:
        sb = await asyncio.to_thread(
            generate_storyboard,
            topic=payload.topic,
            target_age=payload.target_age,
            duration_minutes=payload.duration_minutes,
            series_character_lock=payload.series_character_lock,
            background_only_images=use_bg_only,
            cartoon_dialogue_mode=use_cartoon_tv,
        )
        return {"storyboard": sb.model_dump(), "generated_at": _now_24h()}
    except Exception as exc:
        logger.exception("Storyboard preview failed")
        raise HTTPException(status_code=502, detail=f"שגיאה ביצירת תסריט: {exc}")


@app.post("/api/generate", dependencies=[Depends(require_studio_auth)])
async def start_generation(payload: GenerateRequest):
    readiness = _env_readiness()
    if not readiness["gemini_key_configured"]:
        raise HTTPException(status_code=503, detail="מפתח Gemini חסר. יש להגדיר GEMINI_API_KEY ב-Render.")
    if payload.auto_upload and not readiness["youtube_ready"]:
        raise HTTPException(
            status_code=503,
            detail="העלאה ליוטיוב חסומה: יש להגדיר פרויקט Upload ייעודי mfk110 ואת שלושת משתני OAuth הייעודיים שלו ב-Render.",
        )
    if payload.auto_upload:
        rights = publication_rights_readiness()
        if not rights["ready"]:
            raise HTTPException(
                status_code=403,
                detail="העלאה חסומה עד להשלמת בדיקת זכויות ותיעוד רישיונות: " + "; ".join(rights["reasons"]),
            )
    if payload.privacy_status == "public" and os.getenv("AUTO_PUBLISH_ENABLED", "false").strip().lower() != "true":
        raise HTTPException(
            status_code=403,
            detail="פרסום ציבורי אוטומטי מושבת כברירת מחדל. יש להשלים בדיקות זכויות, בדיקות ערוץ והפעלה מפורשת של AUTO_PUBLISH_ENABLED.",
        )

    job_id = uuid.uuid4().hex[:12]
    now_str = _now_24h()
    job_record = {
        "job_id": job_id,
        "status": "queued",
        "progress": 0,
        "message": "המשימה נוספה לתור...",
        "topic": payload.topic,
        "target_age": payload.target_age,
        "duration_minutes": payload.duration_minutes,
        "voice": normalize_voice(payload.voice),
        "privacy_status": payload.privacy_status,
        "auto_upload": payload.auto_upload,
        "youtube_title": None,
        "current_scene": 0,
        "total_scenes": payload.duration_minutes * 6,
        "created_at": _now_full_24h(),
        "started_time": now_str,
        "updated_at": now_str,
        "logs": [f"[{now_str}] המשימה נוצרה (מזהה: {job_id})"],
        "result": None,
        "error": None,
    }

    with _JOBS_LOCK:
        now_ts = time.time()
        for existing in _JOBS.values():
            if existing.get("status") in {"queued", "running"}:
                last_ts = float(existing.get("last_activity_ts") or now_ts)
                if now_ts - last_ts > 600:
                    existing["status"] = "failed"
                    existing["message"] = "המשימה לא הגיבה מעל 10 דקות ובוטלה אוטומטית."
                    existing["error"] = "Timeout: המשימה נתקעה ושוחררה אוטומטית."
                    existing["updated_at"] = _now_24h()
        active_jobs = sum(1 for job in _JOBS.values() if job.get("status") in {"queued", "running"})
        if active_jobs >= 1:
            raise HTTPException(
                status_code=429,
                detail="כבר מתבצעת הפקה אחת. המתן לסיומה לפני הפקה נוספת.",
            )
        if not readiness["gemini_ready"]:
            raise HTTPException(status_code=503, detail=_quota_block_detail(readiness))
        _JOBS[job_id] = job_record
        if len(_JOBS) > MAX_STORED_JOBS:
            oldest_key = next(iter(_JOBS))
            if oldest_key != job_id:
                del _JOBS[oldest_key]

    _persist_all_jobs()
    worker = threading.Thread(
        target=_run_job_worker,
        args=(job_id, payload),
        name=f"job-{job_id}",
        daemon=True,
    )
    worker.start()

    return {
        "job_id": job_id,
        "status": "queued",
        "started_time": now_str,
    }


@app.post("/api/generate-local", dependencies=[Depends(require_studio_auth)])
async def start_local_generation(payload: GenerateRequest):
    """Start the $0 local route. No Gemini key or quota evidence required."""
    if payload.auto_upload:
        raise HTTPException(
            status_code=403,
            detail="המסלול המקומי מפיק להורדה בלבד. העלאה ליוטיוב דורשת בדיקת זכויות ואישור נפרד.",
        )
    job_id = uuid.uuid4().hex[:12]
    now_str = _now_24h()
    job_record = {
        "job_id": job_id,
        "mode": "local_free",
        "status": "queued",
        "progress": 0,
        "message": "ההפקה המקומית נוספה לתור...",
        "topic": payload.topic,
        "target_age": payload.target_age,
        "duration_minutes": payload.duration_minutes,
        "voice": "Noa (Piper Hebrew)",
        "privacy_status": "private",
        "auto_upload": False,
        "youtube_title": None,
        "current_scene": 0,
        "total_scenes": 18,
        "created_at": _now_full_24h(),
        "started_time": now_str,
        "updated_at": now_str,
        "logs": [f"[{now_str}] משימת הפקה מקומית נוצרה (מזהה: {job_id})"],
        "result": None,
        "error": None,
    }
    with _JOBS_LOCK:
        active_jobs = sum(1 for job in _JOBS.values() if job.get("status") in {"queued", "running"})
        if active_jobs >= 1:
            raise HTTPException(status_code=429, detail="כבר מתבצעת הפקה אחת. המתן לסיומה לפני הפקה נוספת.")
        _JOBS[job_id] = job_record
        if len(_JOBS) > MAX_STORED_JOBS:
            oldest_key = next(iter(_JOBS))
            if oldest_key != job_id:
                del _JOBS[oldest_key]
    _persist_all_jobs()
    threading.Thread(target=_run_local_job_worker, args=(job_id, payload),
                     name=f"local-job-{job_id}", daemon=True).start()
    return {"job_id": job_id, "status": "queued", "started_time": now_str, "engine": "local_free"}


@app.post("/api/generate-kit", dependencies=[Depends(require_studio_auth)])
async def start_animation_kit(payload: GenerateRequest):
    """Generate a downloadable Animation Kit (images + Hebrew WAV narration + I2V motion prompts)."""
    readiness = _env_readiness()
    if not readiness["gemini_key_configured"]:
        raise HTTPException(status_code=503, detail="מפתח Gemini חסר. יש להגדיר GEMINI_API_KEY ב-Render.")

    job_id = uuid.uuid4().hex[:12]
    now_str = _now_24h()
    job_record = {
        "job_id": job_id,
        "mode": "animation_kit",
        "status": "queued",
        "progress": 0,
        "message": "משימת ערכת ההנפשה נוספה לתור...",
        "topic": payload.topic,
        "target_age": payload.target_age,
        "duration_minutes": payload.duration_minutes,
        "voice": normalize_voice(payload.voice),
        "privacy_status": "private",
        "auto_upload": False,
        "youtube_title": None,
        "current_scene": 0,
        "total_scenes": payload.duration_minutes * 6,
        "created_at": _now_full_24h(),
        "started_time": now_str,
        "updated_at": now_str,
        "logs": [f"[{now_str}] נוצרה משימת ערכת הנפשה (מזהה: {job_id})"],
        "result": None,
        "error": None,
    }

    with _JOBS_LOCK:
        now_ts = time.time()
        for existing in _JOBS.values():
            if existing.get("status") in {"queued", "running"}:
                last_ts = float(existing.get("last_activity_ts") or now_ts)
                if now_ts - last_ts > 600:
                    existing["status"] = "failed"
                    existing["message"] = "המשימה לא הגיבה מעל 10 דקות ובוטלה אוטומטית."
                    existing["error"] = "Timeout: המשימה נתקעה ושוחררה אוטומטית."
                    existing["updated_at"] = _now_24h()
        active_jobs = sum(1 for job in _JOBS.values() if job.get("status") in {"queued", "running"})
        if active_jobs >= 1:
            raise HTTPException(
                status_code=429,
                detail="כבר מתבצעת הפקה אחת. המתן לסיומה לפני הפקה נוספת.",
            )
        if not readiness["gemini_ready"]:
            raise HTTPException(status_code=503, detail=_quota_block_detail(readiness))
        _JOBS[job_id] = job_record
        if len(_JOBS) > MAX_STORED_JOBS:
            oldest_key = next(iter(_JOBS))
            if oldest_key != job_id:
                del _JOBS[oldest_key]

    _persist_all_jobs()
    worker = threading.Thread(
        target=_run_kit_worker,
        args=(job_id, payload),
        name=f"kit-{job_id}",
        daemon=True,
    )
    worker.start()

    return {"job_id": job_id, "status": "queued", "started_time": now_str}


@app.get("/api/kits", dependencies=[Depends(require_studio_auth)])
async def list_animation_kits():
    kits = []
    if KIT_DIR.is_dir():
        for kit_dir in sorted(KIT_DIR.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            manifest_path = kit_dir / "kit_manifest.json"
            if kit_dir.is_dir() and manifest_path.is_file():
                try:
                    mf = json.loads(manifest_path.read_text(encoding="utf-8"))
                    kits.append(
                        {
                            "kit_id": kit_dir.name,
                            "youtube_title": mf.get("youtube_title", ""),
                            "scene_count": mf.get("scene_count", 0),
                            "voice": mf.get("voice", "Sulafat"),
                            "kit_download_url": f"/api/download-kit/{kit_dir.name}",
                            "scenes": [
                                {
                                    "scene_number": s.get("scene_number"),
                                    "audio_duration": s.get("audio_duration"),
                                    "narration_he": s.get("narration_he", ""),
                                    "motion_prompt_en": s.get("motion_prompt_en", ""),
                                    "recommended_clip_filename": s.get("recommended_clip_filename", ""),
                                }
                                for s in (mf.get("scenes") or [])
                            ],
                        }
                    )
                except (OSError, json.JSONDecodeError):
                    continue
    return {"kits": kits[:MAX_STORED_KITS]}


@app.get("/api/download-kit/{kit_id}", dependencies=[Depends(require_studio_auth)])
async def download_animation_kit(kit_id: str):
    kit_dir = _resolve_kit_dir(kit_id)
    if kit_dir is None:
        raise HTTPException(status_code=404, detail="ערכת ההנפשה אינה זמינה או שפג תוקפה.")
    zip_path = kit_dir / f"animation_kit_{kit_id}.zip"
    if not zip_path.is_file():
        raise HTTPException(status_code=404, detail="קובץ ה-ZIP של ערכת ההנפשה אינו זמין.")
    return FileResponse(
        path=zip_path,
        media_type="application/zip",
        filename=f"kids-youtube-studio-kit-{kit_id}.zip",
    )


@app.post("/api/assemble-kit/{kit_id}", dependencies=[Depends(require_studio_auth)])
async def assemble_animation_kit(
    kit_id: str,
    clips: list[UploadFile] = File(default=[]),
    auto_upload: bool = Form(default=False),
    privacy_status: Literal["private", "unlisted", "public"] = Form(default="private"),
):
    """Upload animated scene MP4 clips and assemble them with the kit's Hebrew narration."""
    kit_dir = _resolve_kit_dir(kit_id)
    if kit_dir is None:
        raise HTTPException(status_code=404, detail="ערכת ההנפשה אינה זמינה או שפג תוקפה.")
    if len(clips) > MAX_UPLOAD_CLIPS:
        raise HTTPException(status_code=400, detail=f"ניתן להעלות עד {MAX_UPLOAD_CLIPS} קליפים בכל הרכבה.")

    readiness = _env_readiness()
    if auto_upload and not readiness["youtube_ready"]:
        raise HTTPException(
            status_code=503,
            detail="העלאה ליוטיוב חסומה: יש להגדיר פרויקט Upload ייעודי mfk110 ואת שלושת משתני OAuth הייעודיים שלו ב-Render.",
        )
    if auto_upload:
        rights = publication_rights_readiness()
        if not rights["ready"]:
            raise HTTPException(
                status_code=403,
                detail="העלאה חסומה עד להשלמת בדיקת זכויות ותיעוד רישיונות: " + "; ".join(rights["reasons"]),
            )
    if privacy_status == "public" and os.getenv("AUTO_PUBLISH_ENABLED", "false").strip().lower() != "true":
        raise HTTPException(
            status_code=403,
            detail="פרסום ציבורי אוטומטי מושבת כברירת מחדל.",
        )

    job_id = uuid.uuid4().hex[:12]
    upload_staging_dir = KIT_DIR / f"_uploads_{job_id}"
    upload_staging_dir.mkdir(parents=True, exist_ok=True)
    animated_clips: dict[int, Path] = {}

    try:
        for idx, upload in enumerate(clips, start=1):
            raw_bytes = await upload.read()
            if not raw_bytes:
                continue
            if len(raw_bytes) > MAX_CLIP_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail=f"הקליפ '{upload.filename}' גדול מהמותר (מקסימום 45MB לקליפ).",
                )
            scene_num = _extract_scene_number_from_filename(upload.filename or "", idx)
            ext = Path(upload.filename or "clip.mp4").suffix.lower()
            if ext not in {".mp4", ".mov", ".webm", ".mkv"}:
                ext = ".mp4"
            saved_path = upload_staging_dir / f"upload_scene_{scene_num:03d}{ext}"
            saved_path.write_bytes(raw_bytes)
            animated_clips[scene_num] = saved_path
    except Exception:
        shutil.rmtree(upload_staging_dir, ignore_errors=True)
        raise

    now_str = _now_24h()
    job_record = {
        "job_id": job_id,
        "mode": "animated_assembly",
        "status": "queued",
        "progress": 0,
        "message": f"מתחיל הרכבת סרטון מונפש ({len(animated_clips)} קליפים)...",
        "topic": f"הרכבת ערכה #{kit_id}",
        "target_age": "4-6",
        "duration_minutes": 4,
        "voice": "Sulafat",
        "privacy_status": privacy_status,
        "auto_upload": auto_upload,
        "youtube_title": None,
        "current_scene": 0,
        "total_scenes": 0,
        "created_at": _now_full_24h(),
        "started_time": now_str,
        "updated_at": now_str,
        "logs": [f"[{now_str}] נוצרה משימת הרכבה מונפשת (מזהה: {job_id}, ערכה: {kit_id})"],
        "result": None,
        "error": None,
    }

    with _JOBS_LOCK:
        now_ts = time.time()
        for existing in _JOBS.values():
            if existing.get("status") in {"queued", "running"}:
                last_ts = float(existing.get("last_activity_ts") or now_ts)
                if now_ts - last_ts > 600:
                    existing["status"] = "failed"
                    existing["message"] = "המשימה לא הגיבה מעל 10 דקות ובוטלה אוטומטית."
                    existing["error"] = "Timeout: המשימה נתקעה ושוחררה אוטומטית."
                    existing["updated_at"] = _now_24h()
        active_jobs = sum(1 for job in _JOBS.values() if job.get("status") in {"queued", "running"})
        if active_jobs >= 1:
            shutil.rmtree(upload_staging_dir, ignore_errors=True)
            raise HTTPException(
                status_code=429,
                detail="כבר מתבצעת הפקה אחת. המתן לסיומה לפני הפקה נוספת.",
            )
        _JOBS[job_id] = job_record
        if len(_JOBS) > MAX_STORED_JOBS:
            oldest_key = next(iter(_JOBS))
            if oldest_key != job_id:
                del _JOBS[oldest_key]

    def _run_and_cleanup_uploads() -> None:
        try:
            _run_assembly_worker(job_id, kit_dir, animated_clips, privacy_status, auto_upload)
        finally:
            shutil.rmtree(upload_staging_dir, ignore_errors=True)

    _persist_all_jobs()
    worker = threading.Thread(
        target=_run_and_cleanup_uploads,
        name=f"assemble-{job_id}",
        daemon=True,
    )
    worker.start()

    return {
        "job_id": job_id,
        "kit_id": kit_id,
        "animated_clips_received": len(animated_clips),
        "status": "queued",
        "started_time": now_str,
    }


def _resolve_export_file(job_id: str, cache: dict, filename: str) -> Optional[Path]:
    """Cache first, then the on-disk export (survives a same-disk restart)."""
    cached = cache.get(job_id)
    if cached is not None and cached.is_file():
        return cached
    if _JOB_ID_RE.match(job_id or ""):
        candidate = EXPORT_DIR / filename
        if candidate.is_file():
            cache[job_id] = candidate
            return candidate
    return cached


@app.get("/api/download/{job_id}", dependencies=[Depends(require_studio_auth)])
async def download_video(job_id: str):
    video_path = _resolve_export_file(job_id, _EXPORTS, f"{job_id}.mp4")
    if video_path is None or not video_path.is_file():
        raise HTTPException(status_code=404, detail="קובץ הסרטון אינו זמין או שפג תוקפו.")
    return FileResponse(
        path=video_path,
        media_type="video/mp4",
        filename=f"kids-youtube-studio-{job_id}.mp4",
    )


@app.get("/api/download-short/{job_id}", dependencies=[Depends(require_studio_auth)])
async def download_short_video(job_id: str):
    if not _JOB_ID_RE.match(job_id or ""):
        raise HTTPException(status_code=404, detail="מזהה ריצה לא תקין.")
    short_path = _resolve_export_file(job_id, _SHORT_EXPORTS, f"{job_id}_short.mp4")
    if short_path is None or not short_path.is_file():
        raise HTTPException(status_code=404, detail="קובץ ה-Short האנכי אינו זמין או שפג תוקפו.")
    return FileResponse(
        path=short_path,
        media_type="video/mp4",
        filename=f"kids-youtube-studio-{job_id}-short-9x16.mp4",
    )


@app.get("/api/download-thumbnail/{job_id}", dependencies=[Depends(require_studio_auth)])
async def download_thumbnail(job_id: str):
    if not _JOB_ID_RE.match(job_id or ""):
        raise HTTPException(status_code=404, detail="מזהה ריצה לא תקין.")
    thumb_path = _resolve_export_file(job_id, _THUMB_EXPORTS, f"{job_id}_thumb.jpg")
    if thumb_path is None or not thumb_path.is_file():
        raise HTTPException(status_code=404, detail="תמונת ה-Thumbnail אינה זמינה או שפג תוקפה.")
    return FileResponse(
        path=thumb_path,
        media_type="image/jpeg",
        filename=f"kids-youtube-studio-{job_id}-thumbnail.jpg",
    )


@app.get("/api/assets/character-master", dependencies=[Depends(require_studio_auth)])
async def get_character_master_image():
    asset = BASE_DIR / "assets" / "world_kids_character_master.jpg"
    if not asset.is_file():
        raise HTTPException(status_code=404, detail="תמונת המאסטר אינה זמינה.")
    return FileResponse(path=asset, media_type="image/jpeg")


@app.get("/api/canva-status", dependencies=[Depends(require_studio_auth)])
async def canva_status():
    return check_canva_connection()


@app.post("/api/canva/export-job/{job_id}", dependencies=[Depends(require_studio_auth)])
async def export_job_to_canva(job_id: str):
    if not _JOB_ID_RE.match(job_id or ""):
        raise HTTPException(status_code=404, detail="מזהה ריצה לא תקין.")
    thumb_path = _THUMB_EXPORTS.get(job_id)
    if thumb_path is None or not thumb_path.is_file():
        raise HTTPException(status_code=404, detail="תמונת ה-Thumbnail אינה זמינה או שפג תוקפה.")

    with _JOBS_LOCK:
        job = _JOBS.get(job_id) or {}
    title_he = (
        (job.get("result") or {}).get("youtube_title")
        or job.get("youtube_title")
        or job.get("topic")
        or f"פרק {job_id}"
    )

    try:
        exported = export_thumbnail_to_canva_design(thumb_path, title_he=title_he)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Canva export failed for job %s", job_id)
        raise HTTPException(status_code=502, detail=f"שגיאה בשליחת העיצוב ל-Canva: {exc}") from exc

    return {
        "job_id": job_id,
        "design_id": exported.get("design_id"),
        "edit_url": exported.get("edit_url"),
        "view_url": exported.get("view_url"),
    }


@app.get("/api/status/{job_id}", dependencies=[Depends(require_studio_auth)])
async def get_job_status(job_id: str):
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="מזהה ריצה לא נמצא.")
        return dict(job)


@app.post("/api/jobs/{job_id}/cancel", dependencies=[Depends(require_studio_auth)])
async def cancel_stuck_job(job_id: str):
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="מזהה ריצה לא נמצא.")
        if job.get("status") in {"queued", "running"}:
            job["status"] = "failed"
            job["message"] = "המשימה בוטלה ידנית ושוחרר התור להפקה חדשה."
            job["error"] = "בוטל ידנית מהסטודיו."
            job["updated_at"] = _now_24h()
        snapshot = dict(job)
    _persist_job_snapshot(snapshot)
    return {"job_id": job_id, "status": snapshot["status"]}


@app.get("/api/jobs", dependencies=[Depends(require_studio_auth)])
async def list_jobs():
    with _JOBS_LOCK:
        items = list(_JOBS.values())
    items.reverse()
    return {"jobs": items[:10], "server_time": _now_24h()}
