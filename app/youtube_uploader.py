"""YouTube Data API v3 Resumable Uploader for kids-youtube-studio."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Callable, Optional

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

logger = logging.getLogger(__name__)

YOUTUBE_SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]
TOKEN_URI = "https://oauth2.googleapis.com/token"
VALID_PRIVACY_STATUSES = {"private", "unlisted", "public"}


def _build_youtube_client():
    """Authenticate using OAuth refresh token strictly from environment variables."""
    client_id = os.getenv("YOUTUBE_UPLOAD_CLIENT_ID", "").strip()
    client_secret = os.getenv("YOUTUBE_UPLOAD_CLIENT_SECRET", "").strip()
    refresh_token = os.getenv("YOUTUBE_UPLOAD_REFRESH_TOKEN", "").strip()

    missing = [
        name
        for name, val in (
            ("YOUTUBE_UPLOAD_CLIENT_ID", client_id),
            ("YOUTUBE_UPLOAD_CLIENT_SECRET", client_secret),
            ("YOUTUBE_UPLOAD_REFRESH_TOKEN", refresh_token),
        )
        if not val
    ]
    if missing:
        raise RuntimeError(
            f"חסרים משתני סביבה להעלאה ליוטיוב: {', '.join(missing)}"
        )

    upload_project_id = os.getenv("YOUTUBE_UPLOAD_PROJECT_ID", "").strip()
    if not upload_project_id.startswith("mfk110-"):
        raise RuntimeError("YOUTUBE_UPLOAD_PROJECT_ID חייב להתחיל בקידומת mfk110-.")

    creds = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri=TOKEN_URI,
        client_id=client_id,
        client_secret=client_secret,
        scopes=YOUTUBE_SCOPES,
    )
    creds.refresh(Request())
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def check_youtube_oauth() -> None:
    """Validate the dedicated mfk110 upload project OAuth token without uploading."""
    _build_youtube_client()


def upload_video_to_youtube(
    video_path: Path,
    title: str,
    description: str,
    tags: list[str],
    privacy_status: str = "private",
    thumbnail_path: Optional[Path] = None,
    progress_callback: Optional[Callable[[int], None]] = None,
) -> dict:
    """Upload a kids video to YouTube using Resumable Upload.

    - Sets `selfDeclaredMadeForKids: True`
    - Sets `categoryId: "27"` (Education)
    - Uploads the first scene image as thumbnail inside try/except so unverified
      channels do not fail the pipeline.
    """
    if os.getenv("AUTO_UPLOAD_ENABLED", "false").strip().lower() != "true":
        raise RuntimeError("העלאה חסומה: AUTO_UPLOAD_ENABLED אינו true.")
    if not video_path.exists():
        raise FileNotFoundError(f"קובץ הווידאו להעלאה לא נמצא: {video_path}")

    privacy = privacy_status if privacy_status in VALID_PRIVACY_STATUSES else "private"
    youtube = _build_youtube_client()

    body = {
        "snippet": {
            "title": title[:100],
            "description": description[:5000],
            "tags": [t.strip() for t in tags if t and t.strip()][:25],
            "categoryId": "27",
            "defaultLanguage": "he",
            "defaultAudioLanguage": "he",
        },
        "status": {
            "privacyStatus": privacy,
            "selfDeclaredMadeForKids": True,
        },
    }

    media = MediaFileUpload(
        str(video_path),
        mimetype="video/mp4",
        chunksize=5 * 1024 * 1024,
        resumable=True,
    )

    request = youtube.videos().insert(
        part="snippet,status",
        body=body,
        media_body=media,
    )

    response = None
    while response is None:
        status, response = request.next_chunk()
        if status and progress_callback:
            progress_callback(int(status.progress() * 100))

    video_id = response.get("id")
    if not video_id:
        raise RuntimeError(f"העלאת הסרטון ליוטיוב לא החזירה מזהה סרטון: {response}")

    if progress_callback:
        progress_callback(100)

    thumbnail_uploaded = False
    thumbnail_warning: Optional[str] = None

    if thumbnail_path and thumbnail_path.exists():
        try:
            thumb_media = MediaFileUpload(str(thumbnail_path), mimetype="image/jpeg")
            youtube.thumbnails().set(
                videoId=video_id,
                media_body=thumb_media,
            ).execute()
            thumbnail_uploaded = True
        except Exception as exc:
            thumbnail_warning = (
                "העלאת ה-Thumbnail נדלגה (ייתכן שהערוץ טרם אומת להעלאת תמונות ממוזערות מותאמות אישית): "
                f"{exc}"
            )
            logger.warning(thumbnail_warning)

    return {
        "video_id": video_id,
        "video_url": f"https://www.youtube.com/watch?v={video_id}",
        "privacy_status": privacy,
        "thumbnail_uploaded": thumbnail_uploaded,
        "thumbnail_warning": thumbnail_warning,
    }
