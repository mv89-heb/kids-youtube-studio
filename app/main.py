"""FastAPI web server for kids-youtube-studio."""

from __future__ import annotations

import logging
import os
import secrets
import shutil
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Optional

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from app.pipeline import ALLOWED_VOICES, is_bg_music_ready, normalize_voice, run_video_pipeline
from app.youtube_uploader import check_youtube_oauth
from app.rights import publication_rights_readiness
from app import automation_store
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

_basic_auth = HTTPBasic(auto_error=False)


def require_studio_auth(
    credentials: Optional[HTTPBasicCredentials] = Depends(_basic_auth),
) -> None:
    """Fail closed unless the operator supplies the configured HTTP Basic credentials."""
    expected_password = os.getenv("STUDIO_ACCESS_PASSWORD", "").strip()
    if not expected_password:
        raise HTTPException(
            status_code=503,
            detail="הסטודיו נעול: מנהל המערכת חייב להגדיר STUDIO_ACCESS_PASSWORD ב-Render.",
        )

    valid = (
        credentials is not None
        and secrets.compare_digest(credentials.username, "admin")
        and secrets.compare_digest(credentials.password, expected_password)
    )
    if not valid:
        raise HTTPException(
            status_code=401,
            detail="נדרשת הזדהות כדי לגשת לסטודיו.",
            headers={"WWW-Authenticate": 'Basic realm="Kids YouTube Studio", charset="UTF-8"'},
        )


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Cache-Control"] = "no-store"
    return response

# Thread-safe in-memory job store
_JOBS_LOCK = threading.Lock()
_JOBS: dict[str, dict] = {}
MAX_STORED_JOBS = 25
EXPORT_DIR = Path(os.getenv("EXPORT_DIR", "/tmp/kids-youtube-studio-exports"))
EXPORT_TTL_SECONDS = 12 * 60 * 60
MAX_EXPORT_FILES = 3
_EXPORTS: dict[str, Path] = {}


def _preserve_generated_video(job_id: str, source_path: Path) -> dict:
    """Keep a short-lived downloadable copy outside the per-job temp directory."""
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    now = time.time()
    candidates = sorted(EXPORT_DIR.glob("*.mp4"), key=lambda item: item.stat().st_mtime)
    for candidate in list(candidates):
        try:
            if now - candidate.stat().st_mtime > EXPORT_TTL_SECONDS:
                candidate.unlink(missing_ok=True)
                candidates.remove(candidate)
                for key, value in list(_EXPORTS.items()):
                    if value == candidate:
                        _EXPORTS.pop(key, None)
        except OSError:
            logger.warning("Could not expire old video export %s", candidate.name)
    while len(candidates) >= MAX_EXPORT_FILES:
        oldest = candidates.pop(0)
        try:
            oldest.unlink(missing_ok=True)
        except OSError:
            logger.warning("Could not remove old video export %s", oldest.name)
        for key, value in list(_EXPORTS.items()):
            if value == oldest:
                _EXPORTS.pop(key, None)
    destination = EXPORT_DIR / f"{job_id}.mp4"
    shutil.copy2(source_path, destination)
    _EXPORTS[job_id] = destination
    return {"download_url": f"/api/download/{job_id}", "download_expires_in_hours": 12}


def _now_24h() -> str:
    return datetime.now().strftime("%H:%M:%S")


def _now_full_24h() -> str:
    return datetime.now().strftime("%d/%m/%Y %H:%M:%S")


def _env_readiness() -> dict[str, bool]:
    gemini_ready = bool(os.getenv("GEMINI_API_KEY", "").strip())
    youtube_ready = (
        all(bool(os.getenv(key, "").strip()) for key in (
            "YOUTUBE_UPLOAD_CLIENT_ID",
            "YOUTUBE_UPLOAD_CLIENT_SECRET",
            "YOUTUBE_UPLOAD_REFRESH_TOKEN",
        ))
        and os.getenv("YOUTUBE_UPLOAD_PROJECT_ID", "").strip().startswith("mfk110-")
    )
    bg_music_ready = is_bg_music_ready()
    return {
        "gemini_ready": gemini_ready,
        "youtube_ready": youtube_ready,
        "bg_music_ready": bg_music_ready,
    }


class GenerateRequest(BaseModel):
    topic: str = Field(..., min_length=2, max_length=260, description="נושא הסרטון")
    target_age: str = Field(default="4-6", min_length=1, max_length=30, description="גיל יעד")
    duration_minutes: int = Field(default=4, ge=3, le=5, description="אורך הסרטון בדקות (3-5)")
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
    auto_upload: bool = Field(default=True, description="האם להעלות אוטומטית ליוטיוב")
    series_character_lock: bool = Field(
        default=True,
        description="נעילת הדמות המקורית הקבועה של עולם הקטנטנים",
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


def _persist_automation_job_state(job_id: str, status: str, error: str | None = None) -> None:
    if not os.getenv("DATABASE_URL", "").strip():
        return
    try:
        automation_store.update_by_job_id(job_id, status=status, error=error)
    except Exception:
        logger.exception("Could not persist scheduled automation status for job %s", job_id)


def _append_log(job_id: str, message: str) -> None:
    entry = f"[{_now_24h()}] {message}"
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if not job:
            return
        logs: list[str] = job.setdefault("logs", [])
        if not logs or logs[-1] != entry:
            logs.append(entry)
            if len(logs) > 60:
                del logs[:-60]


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
            progress_callback=on_progress,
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


@app.post("/api/generate", dependencies=[Depends(require_studio_auth)])
async def start_generation(payload: GenerateRequest):
    readiness = _env_readiness()
    if not readiness["gemini_ready"]:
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
        active_jobs = sum(1 for job in _JOBS.values() if job.get("status") in {"queued", "running"})
        if active_jobs >= 1:
            raise HTTPException(
                status_code=429,
                detail="כבר מתבצעת הפקה אחת. המתן לסיומה לפני הפקה נוספת.",
            )
        _JOBS[job_id] = job_record
        if len(_JOBS) > MAX_STORED_JOBS:
            oldest_key = next(iter(_JOBS))
            if oldest_key != job_id:
                del _JOBS[oldest_key]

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


@app.get("/api/download/{job_id}", dependencies=[Depends(require_studio_auth)])
async def download_video(job_id: str):
    video_path = _EXPORTS.get(job_id)
    if video_path is None or not video_path.is_file():
        raise HTTPException(status_code=404, detail="קובץ הסרטון אינו זמין או שפג תוקפו.")
    return FileResponse(
        path=video_path,
        media_type="video/mp4",
        filename=f"kids-youtube-studio-{job_id}.mp4",
    )


@app.get("/api/status/{job_id}", dependencies=[Depends(require_studio_auth)])
async def get_job_status(job_id: str):
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="מזהה ריצה לא נמצא.")
        return dict(job)


@app.get("/api/jobs", dependencies=[Depends(require_studio_auth)])
async def list_jobs():
    with _JOBS_LOCK:
        items = list(_JOBS.values())
    items.reverse()
    return {"jobs": items[:10], "server_time": _now_24h()}
