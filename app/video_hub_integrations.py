"""Integration inventory and fail-closed scene router for external video tools.

This module describes integration surfaces; it does not claim a working connector.
Only trusted server-side quota attestations can make a provider route eligible.
No provider call is made by route_scene_preview().
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

MAX_EVIDENCE_AGE = timedelta(minutes=30)

# status is deliberately blocked until a real adapter, account entitlement,
# zero-cost quota, and model/license checks have all been verified.
_INTEGRATIONS: tuple[dict[str, Any], ...] = (
    {"id": "ltx-2-5", "name": "LTX-2.5", "kind": "local_runtime", "tasks": ["text_to_video", "image_to_video"], "priority": 10, "status": "unknown_blocked", "surface": "Kaggle / local GPU", "notes": "Open weights; requires compatible GPU/runtime and model-license review. Preferred local candidate."},
    {"id": "wan-2-2", "name": "Wan 2.2", "kind": "local_runtime", "tasks": ["text_to_video", "image_to_video"], "priority": 20, "status": "unknown_blocked", "surface": "Kaggle / local GPU", "notes": "Candidate only; checkpoint, VRAM and license must be verified."},
    {"id": "cogvideox-1-5", "name": "CogVideoX 1.5", "kind": "local_runtime", "tasks": ["text_to_video", "image_to_video"], "priority": 30, "status": "unknown_blocked", "surface": "Kaggle / local GPU", "notes": "Candidate only; hardware requirements are substantial."},
    {"id": "hunyuan-video", "name": "HunyuanVideo", "kind": "local_runtime", "tasks": ["text_to_video"], "priority": 40, "status": "unknown_blocked", "surface": "Kaggle / local GPU", "notes": "Candidate only; hardware and license review required."},
    {"id": "mochi", "name": "Mochi", "kind": "local_runtime", "tasks": ["text_to_video"], "priority": 50, "status": "unknown_blocked", "surface": "Kaggle / local GPU", "notes": "Candidate only; hardware and license review required."},
    {"id": "skyreels", "name": "SkyReels", "kind": "local_runtime", "tasks": ["text_to_video", "image_to_video"], "priority": 60, "status": "unknown_blocked", "surface": "Kaggle / local GPU", "notes": "Candidate only; hardware and license review required."},
    {"id": "kling-mcp", "name": "Kling MCP / API", "kind": "mcp", "tasks": ["text_to_video", "image_to_video", "video_to_video"], "priority": 100, "status": "paid_blocked", "surface": "Claude / MCP / API", "notes": "MCP connectivity does not grant free API credits; paid API routes are blocked."},
    {"id": "runway-api", "name": "Runway API", "kind": "api", "tasks": ["text_to_video", "image_to_video", "video_to_video"], "priority": 110, "status": "paid_blocked", "surface": "API", "notes": "Per-generation credits; blocked under the free-credits-only policy unless a verified $0 grant exists."},
    {"id": "veo-api", "name": "Google Veo API", "kind": "api", "tasks": ["text_to_video", "image_to_video"], "priority": 120, "status": "unknown_blocked", "surface": "Gemini / API", "notes": "Web-app allowances do not prove API quota. Exact model and project quota required."},
    {"id": "higgsfield", "name": "Higgsfield", "kind": "mcp_or_api", "tasks": ["text_to_video", "image_to_video"], "priority": 130, "status": "unknown_blocked", "surface": "ChatGPT / MCP / API", "notes": "Connector availability and zero-cost entitlement must be verified separately."},
    {"id": "treza", "name": "Treza", "kind": "mcp_or_api", "tasks": ["text_to_video", "image_to_video"], "priority": 140, "status": "unknown_blocked", "surface": "ChatGPT / Claude / Gemini / MCP", "notes": "Integration claim is not proof of a server API or free quota."},
    {"id": "creative-claw", "name": "Creative Claw", "kind": "mcp_or_api", "tasks": ["text_to_video", "image_to_video", "compose"], "priority": 150, "status": "unknown_blocked", "surface": "ChatGPT / Claude / Codex", "notes": "Signup credits are not treated as recurring free entitlement."},
    {"id": "chatcut", "name": "ChatCut", "kind": "desktop", "tasks": ["video_to_video", "compose"], "priority": 160, "status": "manual_only", "surface": "Desktop / Antigravity / MCP", "notes": "Local timeline editing requires a desktop adapter; not an unattended server worker."},
    {"id": "adobe-firefly", "name": "Adobe Firefly", "kind": "mcp_or_api", "tasks": ["text_to_video", "image_to_video"], "priority": 170, "status": "unknown_blocked", "surface": "Claude connector / Adobe", "notes": "Plan credits, partner-model credits and API entitlement must be verified separately."},
    {"id": "eddie", "name": "Eddie", "kind": "desktop", "tasks": ["compose", "video_to_video"], "priority": 180, "status": "manual_only", "surface": "Desktop editor integrations", "notes": "Timeline export is not an unattended generation API."},
    {"id": "davinci-resolve", "name": "DaVinci Resolve", "kind": "desktop", "tasks": ["compose", "video_to_video"], "priority": 190, "status": "manual_only", "surface": "Desktop / scripting", "notes": "Editing workstation integration; Studio license and local runtime are separate."},
    {"id": "google-flow", "name": "Google Flow", "kind": "web_ui", "tasks": ["text_to_video", "image_to_video"], "priority": 200, "status": "manual_only", "surface": "Gemini / Antigravity", "notes": "Web product; no unattended server API entitlement assumed."},
)

def list_integrations() -> list[dict[str, Any]]:
    """Return a defensive copy suitable for the authenticated dashboard."""
    return [dict(item, tasks=list(item["tasks"]), automatic_execution=False) for item in _INTEGRATIONS]


def _evidence_is_eligible(item: dict[str, Any], evidence: dict[str, Any], now: datetime) -> tuple[bool, list[str]]:
    reasons: list[str] = []
    if item["status"] not in {"ready_free", "limited_free"}:
        reasons.append(f"provider_status:{item['status']}")
    if evidence.get("integration_ready") is not True:
        reasons.append("adapter_not_verified")
    if evidence.get("verified") is not True:
        reasons.append("free_quota_not_verified")
    if evidence.get("license_approved") is not True:
        reasons.append("license_not_approved")
    try:
        credits = float(evidence.get("free_credits_remaining", 0))
        if credits <= 0:
            reasons.append("no_free_credits_remaining")
    except (TypeError, ValueError):
        reasons.append("free_credit_balance_invalid")
    try:
        cost = float(evidence.get("cost_usd"))
        if cost != 0.0:
            reasons.append("cost_is_not_zero")
    except (TypeError, ValueError):
        reasons.append("zero_cost_not_proven")
    try:
        checked = datetime.fromisoformat(str(evidence.get("checked_at", "")).replace("Z", "+00:00"))
        if checked.tzinfo is None:
            checked = checked.replace(tzinfo=timezone.utc)
        if now - checked > MAX_EVIDENCE_AGE or checked > now + timedelta(minutes=2):
            reasons.append("quota_evidence_stale")
    except (TypeError, ValueError):
        reasons.append("quota_check_timestamp_missing")
    return not reasons, reasons


def route_scene_preview(
    task: str,
    scene_kind: str = "character_action",
    *,
    trusted_evidence: dict[str, dict[str, Any]] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Rank suitable engines; select only when trusted server evidence proves $0.

    The public API must call this with no client-provided evidence. This function
    is a planner only and never invokes MCP, API, CLI, desktop or GPU providers.
    """
    if task not in {"text_to_video", "image_to_video", "video_to_video", "compose"}:
        raise ValueError("Unsupported video task.")
    evidence_map = trusted_evidence or {}
    current = now or datetime.now(timezone.utc)
    candidates = [item for item in _INTEGRATIONS if task in item["tasks"]]
    if scene_kind == "environment_broll":
        candidates.sort(key=lambda item: (0 if item["kind"] == "local_runtime" else 1, item["priority"]))
    elif scene_kind == "character_action":
        candidates.sort(key=lambda item: (0 if task == "image_to_video" and item["kind"] == "local_runtime" else 1, item["priority"]))
    else:
        candidates.sort(key=lambda item: item["priority"])

    ranked = []
    selected = None
    for item in candidates:
        allowed, reasons = _evidence_is_eligible(item, evidence_map.get(item["id"], {}), current)
        ranked.append({
            "provider_id": item["id"],
            "name": item["name"],
            "kind": item["kind"],
            "status": item["status"],
            "eligible": allowed,
            "blocked_reasons": reasons,
            "priority": item["priority"],
        })
        if allowed and selected is None:
            selected = item["id"]
    return {
        "task": task,
        "scene_kind": scene_kind,
        "selected_provider_id": selected,
        "execution_started": False,
        "monetary_ceiling_usd": 0.0,
        "candidates": ranked,
        "message": "לא נמצא מנוע מאומת עם מתאם פעיל, רישיון תקין ומכסה חינמית בעלות $0." if selected is None else "נבחר מנוע מתאים; נדרש שלב ביצוע נפרד ומבוקר.",
    }
