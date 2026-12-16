"""Canva Connect REST API v1 client for kids-youtube-studio (עולם הקטנטנים).

Supports:
1. OAuth2 access token retrieval / automatic refresh strictly via environment variables:
   - CANVA_ACCESS_TOKEN (optional direct token)
   - CANVA_CLIENT_ID, CANVA_CLIENT_SECRET, CANVA_REFRESH_TOKEN (refresh flow)
   - CANVA_THUMBNAIL_TEMPLATE_ID (optional Brand Template ID for automatic thumbnails)
2. Preflight connection check (`GET /v1/users/me/profile`).
3. Automatic 1280x720 YouTube Thumbnail generation via Brand Template Autofill
   (Upload hero frame -> Autofill Hebrew title/image -> Export JPG).
4. One-click "Open in Canva" export: uploads an episode thumbnail and creates an
   editable 1280x720 Canva design returning `edit_url`.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import os
import time
from pathlib import Path
from typing import Optional

import requests
from PIL import Image, ImageOps

logger = logging.getLogger(__name__)

CANVA_API_BASE = "https://api.canva.com/rest/v1"
PROJECT_ROOT = Path(__file__).resolve().parent.parent
CANVA_LINKS_PATH = PROJECT_ROOT / "assets" / "canva_brand_links.json"


def load_canva_brand_links() -> dict:
    """Load non-secret Canva brand folder & template links stored in assets/."""
    if not CANVA_LINKS_PATH.exists():
        return {}
    try:
        data = json.loads(CANVA_LINKS_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def get_canva_readiness() -> dict:
    """Return non-secret Canva readiness status for the authenticated Studio UI."""
    has_token = bool(os.getenv("CANVA_ACCESS_TOKEN", "").strip())
    has_refresh = all(
        bool(os.getenv(k, "").strip())
        for k in ("CANVA_CLIENT_ID", "CANVA_CLIENT_SECRET", "CANVA_REFRESH_TOKEN")
    )
    has_template = bool(os.getenv("CANVA_THUMBNAIL_TEMPLATE_ID", "").strip())
    links = load_canva_brand_links()

    return {
        "auth_configured": has_token or has_refresh,
        "template_configured": has_template,
        "api_ready": (has_token or has_refresh) and has_template,
        "brand_links": links,
    }


def _get_canva_access_token() -> Optional[str]:
    """Obtain a valid Canva Connect API bearer token from environment variables."""
    direct = os.getenv("CANVA_ACCESS_TOKEN", "").strip()
    if direct:
        return direct

    client_id = os.getenv("CANVA_CLIENT_ID", "").strip()
    client_secret = os.getenv("CANVA_CLIENT_SECRET", "").strip()
    refresh_token = os.getenv("CANVA_REFRESH_TOKEN", "").strip()
    if not (client_id and client_secret and refresh_token):
        return None

    basic = base64.b64encode(f"{client_id}:{client_secret}".encode("utf-8")).decode("ascii")
    resp = requests.post(
        f"{CANVA_API_BASE}/oauth/token",
        headers={
            "Authorization": f"Basic {basic}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        data={
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        },
        timeout=30,
    )
    resp.raise_for_status()
    token = resp.json().get("access_token")
    if not token:
        raise RuntimeError("תגובת ה-OAuth של Canva לא כללה access_token.")
    return token


def check_canva_connection() -> dict:
    """Verify Canva Connect API credentials without exposing secrets."""
    readiness = get_canva_readiness()
    if not readiness["auth_configured"]:
        return {
            "ok": False,
            "configured": False,
            "template_configured": readiness["template_configured"],
            "message": "חיבור Canva Connect API טרם הוגדר (הגדר CANVA_CLIENT_ID/SECRET/REFRESH_TOKEN או CANVA_ACCESS_TOKEN ב-Render).",
            "brand_links": readiness["brand_links"],
        }

    try:
        token = _get_canva_access_token()
        resp = requests.get(
            f"{CANVA_API_BASE}/users/me/profile",
            headers={"Authorization": f"Bearer {token}"},
            timeout=20,
        )
        resp.raise_for_status()
        profile = resp.json().get("profile", {})
        display_name = profile.get("display_name") or "משתמש Canva"
        return {
            "ok": True,
            "configured": True,
            "template_configured": readiness["template_configured"],
            "display_name": display_name,
            "message": f"מחובר ל-Canva ({display_name})"
            + (" • תבנית Thumbnail פעילה" if readiness["template_configured"] else " • ניתן לשלוח עיצובים לעריכה"),
            "brand_links": readiness["brand_links"],
        }
    except Exception as exc:
        logger.warning("Canva preflight check failed: %s", exc)
        return {
            "ok": False,
            "configured": True,
            "template_configured": readiness["template_configured"],
            "message": f"שגיאה באימות מול Canva API: {exc}",
            "brand_links": readiness["brand_links"],
        }


def _poll_canva_job(url: str, headers: dict, timeout_seconds: int = 90) -> dict:
    """Poll a Canva Connect async job endpoint until success or failure."""
    deadline = time.time() + timeout_seconds
    wait = 2.0
    while time.time() < deadline:
        resp = requests.get(url, headers=headers, timeout=30)
        resp.raise_for_status()
        payload = resp.json()
        job = payload.get("job", payload)
        status = job.get("status")
        if status == "success":
            return job
        if status == "failed":
            raise RuntimeError(f"משימת Canva נכשלה: {job.get('error')}")
        time.sleep(wait)
        wait = min(6.0, wait * 1.35)
    raise TimeoutError(f"תם הזמן להמתנה למשימת Canva: {url}")


def _upload_asset_to_canva(image_path: Path, headers: dict) -> str:
    """Upload a local JPG/PNG image to Canva and return its asset_id."""
    name_b64 = base64.b64encode(image_path.stem.encode("utf-8")).decode("ascii")
    upload_headers = {
        **headers,
        "Content-Type": "application/octet-stream",
        "Asset-Upload-Metadata": json.dumps({"name_base64": name_b64}),
    }
    resp = requests.post(
        f"{CANVA_API_BASE}/asset-uploads",
        headers=upload_headers,
        data=image_path.read_bytes(),
        timeout=60,
    )
    resp.raise_for_status()
    job_id = resp.json()["job"]["id"]
    done = _poll_canva_job(f"{CANVA_API_BASE}/asset-uploads/{job_id}", headers)
    asset_id = done.get("asset", {}).get("id")
    if not asset_id:
        raise RuntimeError(f"העלאת הנכס ל-Canva לא החזירה asset ID: {done}")
    return asset_id


def _build_autofill_data(
    dataset: dict,
    asset_id: str,
    title_he: str,
    subtitle_he: str,
    badge_he: str,
) -> dict:
    """Map episode title/subtitle/badge/image onto a Canva Brand Template dataset."""
    data: dict = {}
    text_fields: list[str] = []
    image_fields: list[str] = []

    for field_name, spec in dataset.items():
        ftype = spec.get("type")
        if ftype == "image":
            image_fields.append(field_name)
        elif ftype == "text":
            text_fields.append(field_name)

    if image_fields:
        data[image_fields[0]] = {"type": "image", "asset_id": asset_id}

    assigned_texts: set[str] = set()
    for name in text_fields:
        low = name.lower()
        if any(k in low for k in ("title", "headline", "episode", "כותרת")):
            data[name] = {"type": "text", "text": title_he[:70]}
            assigned_texts.add(name)
        elif any(k in low for k in ("sub", "desc", "tagline", "משנה")):
            data[name] = {"type": "text", "text": subtitle_he[:60]}
            assigned_texts.add(name)
        elif any(k in low for k in ("badge", "series", "brand", "סדרה")):
            data[name] = {"type": "text", "text": badge_he[:30]}
            assigned_texts.add(name)

    remaining = [n for n in text_fields if n not in assigned_texts]
    fallback_values = [title_he[:70], subtitle_he[:60], badge_he[:30]]
    for name, val in zip(remaining, fallback_values):
        data[name] = {"type": "text", "text": val}

    return data


def generate_thumbnail_via_canva(
    scene_image_path: Path,
    title_he: str,
    output_path: Path,
    subtitle_he: str = "סיפורים מקוריים לילדים",
    badge_he: str = "עולם הקטנטנים",
) -> Path:
    """Generate a 1280x720 YouTube Thumbnail by autofilling a Canva Brand Template."""
    template_id = os.getenv("CANVA_THUMBNAIL_TEMPLATE_ID", "").strip()
    token = _get_canva_access_token()
    if not (token and template_id):
        raise RuntimeError("Canva Connect API credentials or CANVA_THUMBNAIL_TEMPLATE_ID not configured.")

    headers = {"Authorization": f"Bearer {token}"}

    ds_resp = requests.get(
        f"{CANVA_API_BASE}/brand-templates/{template_id}/dataset",
        headers=headers,
        timeout=30,
    )
    ds_resp.raise_for_status()
    dataset = ds_resp.json().get("dataset", {})

    asset_id = _upload_asset_to_canva(scene_image_path, headers)

    autofill_payload = {
        "brand_template_id": template_id,
        "title": f"{badge_he} - {title_he}"[:80],
        "data": _build_autofill_data(dataset, asset_id, title_he, subtitle_he, badge_he),
    }
    af_resp = requests.post(
        f"{CANVA_API_BASE}/autofills",
        headers={**headers, "Content-Type": "application/json"},
        json=autofill_payload,
        timeout=30,
    )
    af_resp.raise_for_status()
    af_job_id = af_resp.json()["job"]["id"]
    af_done = _poll_canva_job(f"{CANVA_API_BASE}/autofills/{af_job_id}", headers)
    design_id = af_done.get("result", {}).get("design", {}).get("id")
    if not design_id:
        raise RuntimeError(f"Canva autofill did not return a design ID: {af_done}")

    exp_resp = requests.post(
        f"{CANVA_API_BASE}/exports",
        headers={**headers, "Content-Type": "application/json"},
        json={
            "design_id": design_id,
            "format": {
                "type": "jpg",
                "width": 1280,
                "height": 720,
                "quality": 92,
            },
        },
        timeout=30,
    )
    exp_resp.raise_for_status()
    exp_job_id = exp_resp.json()["job"]["id"]
    exp_done = _poll_canva_job(f"{CANVA_API_BASE}/exports/{exp_job_id}", headers)
    urls = exp_done.get("urls") or []
    if not urls:
        raise RuntimeError(f"Canva export returned no download URLs: {exp_done}")

    dl = requests.get(urls[0], timeout=60)
    dl.raise_for_status()
    with Image.open(io.BytesIO(dl.content)) as img:
        fitted = ImageOps.fit(img.convert("RGB"), (1280, 720), method=Image.Resampling.LANCZOS)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        fitted.save(output_path, format="JPEG", quality=92, optimize=True)

    return output_path


def export_thumbnail_to_canva_design(
    thumbnail_path: Path,
    title_he: str,
) -> dict:
    """Upload a completed episode thumbnail to Canva and create an editable 1280x720 design."""
    if not thumbnail_path.is_file():
        raise FileNotFoundError(f"קובץ ה-Thumbnail לא נמצא: {thumbnail_path}")

    token = _get_canva_access_token()
    if not token:
        raise RuntimeError("חיבור Canva Connect API אינו מוגדר בשרת.")

    headers = {"Authorization": f"Bearer {token}"}
    asset_id = _upload_asset_to_canva(thumbnail_path, headers)

    resp = requests.post(
        f"{CANVA_API_BASE}/designs",
        headers={**headers, "Content-Type": "application/json"},
        json={
            "design_type": {"type": "custom", "width": 1280, "height": 720},
            "asset_id": asset_id,
            "title": f"עולם הקטנטנים — {title_he}"[:100],
        },
        timeout=30,
    )
    resp.raise_for_status()
    design = resp.json().get("design", {})
    urls = design.get("urls", {})
    return {
        "design_id": design.get("id"),
        "asset_id": asset_id,
        "edit_url": urls.get("edit_url"),
        "view_url": urls.get("view_url"),
    }
