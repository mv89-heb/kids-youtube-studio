"""Fail-closed publication rights manifest validation."""
from __future__ import annotations
import json
import os
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MANIFEST = PROJECT_ROOT / "assets" / "content_rights_manifest.json"
REQUIRED_ASSET_TYPES = {"image_generation", "voice"}

def _manifest_path() -> Path:
    configured = os.getenv("CONTENT_RIGHTS_MANIFEST_PATH", "").strip()
    return Path(configured) if configured else DEFAULT_MANIFEST

def publication_rights_readiness(video_model: str | None = None) -> dict[str, Any]:
    """Check owner-reviewed rights evidence; never infer or manufacture a license."""
    path = _manifest_path()
    if not path.is_file():
        return {"ready": False, "reasons": [f"קובץ זכויות חסר: {path.name}"]}
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"ready": False, "reasons": ["קובץ הזכויות אינו JSON תקין או אינו קריא."]}
    if not isinstance(manifest, dict):
        return {"ready": False, "reasons": ["מבנה קובץ הזכויות אינו תקין."]}
    reasons: list[str] = []
    if manifest.get("approved_for_publication") is not True:
        reasons.append("נדרש אישור מפורש approved_for_publication=true.")
    if not str(manifest.get("approved_by", "")).strip():
        reasons.append("חסר שם המאשר האחראי.")
    if not str(manifest.get("reviewed_at", "")).strip():
        reasons.append("חסר תאריך בדיקת הזכויות.")
    assets = manifest.get("assets")
    if not isinstance(assets, list):
        assets = []
    required_types = set(REQUIRED_ASSET_TYPES)
    if os.getenv("BG_MUSIC_LICENSE_CONFIRMED", "false").strip().lower() == "true":
        required_types.add("music")
    model = (video_model or os.getenv("VIDEO_GENERATION_MODEL", "")).strip()
    if model:
        required_types.add("video_generation")
    for asset_type in sorted(required_types):
        candidates = [item for item in assets if isinstance(item, dict) and item.get("type") == asset_type]
        valid = any(
            (asset_type != "video_generation" or model.lower() in str(item.get("model", "")).strip().lower())
            and item.get("commercial_use_confirmed") is True
            and str(item.get("provider", "")).strip()
            and str(item.get("license", "")).strip()
            and str(item.get("evidence_url", "")).strip().startswith("https://")
            for item in candidates
        )
        if not valid:
            reasons.append(f"חסרה ראיית רישיון לשימוש מסחרי עבור {asset_type}.")
    return {"ready": not reasons, "reasons": reasons, "manifest_path": path.name}


def is_provider_approved_for_upload(asset_type: str, provider_keyword: str) -> bool:
    """Return True only when the owner's approved rights manifest explicitly covers this provider."""
    path = _manifest_path()
    if not path.is_file():
        return False
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    if not isinstance(manifest, dict) or manifest.get("approved_for_publication") is not True:
        return False
    assets = manifest.get("assets")
    if not isinstance(assets, list):
        return False
    needle = provider_keyword.strip().lower()
    if not needle:
        return False
    return any(
        isinstance(item, dict)
        and item.get("type") == asset_type
        and item.get("commercial_use_confirmed") is True
        and needle in str(item.get("provider", "")).strip().lower()
        and str(item.get("license", "")).strip()
        and str(item.get("evidence_url", "")).strip().startswith("https://")
        for item in assets
    )
