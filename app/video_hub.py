"""Provider registry and fail-closed execution policy for the AI Video Hub.

The catalog is descriptive. No provider is executable until account-specific,
fresh quota evidence and license approval are supplied by trusted server code.
Client requests can never submit quota or license evidence.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal

AdapterType = Literal["local", "kaggle", "api", "manual", "utility"]
ProviderStatus = Literal[
    "ready_free", "limited_free", "manual_only", "paid_blocked",
    "unknown_blocked", "license_blocked", "unsupported",
]
SubmissionState = Literal["not_submitted", "rejected", "accepted", "unknown"]


@dataclass(frozen=True)
class Provider:
    provider_id: str
    name: str
    model: str
    adapter_type: AdapterType
    tasks: tuple[str, ...]
    status: ProviderStatus
    entitlement_type: str
    cost_usd: float | None
    license_status: str
    notes: str
    docs_url: str | None = None

    def public_dict(self) -> dict:
        item = asdict(self)
        item["tasks"] = list(self.tasks)
        item["executable"] = False
        return item


@dataclass(frozen=True)
class QuotaEvidence:
    """Trusted server-side quota snapshot; never accept this object from a client."""
    verified: bool
    source: str
    checked_at: datetime
    remaining_units: float
    cost_per_unit_usd: float
    entitlement: str


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    provider_id: str
    task: str
    reasons: tuple[str, ...]

    def public_dict(self) -> dict:
        return {
            "allowed": self.allowed,
            "provider_id": self.provider_id,
            "task": self.task,
            "reasons": list(self.reasons),
            "monetary_ceiling_usd": 0.0,
        }


# Status reflects what this application has actually verified, not marketing claims.
# New providers default to blocked. Web credits are never treated as API credits.
_PROVIDERS: tuple[Provider, ...] = (
    Provider("kaggle-ltx-095", "Kaggle + LTX-Video 0.9.5", "Lightricks/LTX-Video-0.9.5", "kaggle",
             ("image_to_video",), "unknown_blocked", "kaggle_gpu_quota", None,
             "open_rail_m_review_required", "Integrated character-action engine in the hybrid Kaggle kernel. Free GPU quota and publication license review remain mandatory."),
    Provider("cogvideox-2b", "Kaggle + CogVideoX-2B", "zai-org/CogVideoX-2b", "kaggle",
             ("text_to_video",), "unknown_blocked", "kaggle_gpu_quota", None,
             "apache-2.0", "Integrated environment-b-roll engine. English prompts; 6-second 8fps clips at 720x480; T4 requires INT8 quantization, P100 is excluded, Ampere+ GPUs require sufficient VRAM. Not benchmarked on this account yet."),
    Provider("wan-22", "Wan 2.2", "Wan 2.2", "kaggle",
             ("text_to_video", "image_to_video"), "unknown_blocked", "kaggle_gpu_quota", None,
             "review_required", "Candidate only; not integrated or benchmarked."),
    Provider("hunyuan-video", "HunyuanVideo", "HunyuanVideo", "kaggle",
             ("text_to_video",), "unknown_blocked", "kaggle_gpu_quota", None,
             "review_required", "Candidate only; verify hardware, model license and runtime."),
    Provider("cogvideox", "CogVideoX family", "Multiple CogVideoX checkpoints", "kaggle",
             ("text_to_video", "image_to_video"), "unknown_blocked", "kaggle_gpu_quota", None,
             "model_dependent", "Family catalog entry only; the integrated runtime currently targets CogVideoX-2B text-to-video."),
    Provider("mochi", "Mochi", "Mochi", "kaggle",
             ("text_to_video",), "unknown_blocked", "kaggle_gpu_quota", None,
             "review_required", "Candidate only; verify model license and runtime."),
    Provider("skyreels", "SkyReels", "SkyReels", "kaggle",
             ("text_to_video", "image_to_video"), "unknown_blocked", "kaggle_gpu_quota", None,
             "review_required", "Candidate only; verify model license and runtime."),
    Provider("open-sora", "Open-Sora", "Open-Sora", "kaggle",
             ("text_to_video",), "unknown_blocked", "kaggle_gpu_quota", None,
             "review_required", "Research candidate; verify model license and runtime."),
    Provider("comfyui", "ComfyUI", "User-managed workflows", "manual",
             ("workflow", "image_to_video", "text_to_video"), "manual_only", "local_hardware", None,
             "workflow_dependent", "No managed worker connection is configured."),
    Provider("animatediff", "AnimateDiff", "AnimateDiff", "manual",
             ("image_to_video",), "manual_only", "local_hardware", None,
             "review_required", "Candidate; local runtime and checkpoint license must be verified."),
    Provider("liveportrait", "LivePortrait", "LivePortrait", "manual",
             ("portrait_animation",), "manual_only", "local_hardware", None,
             "review_required", "Candidate; use only with authorized character/voice assets."),
    Provider("musetalk", "MuseTalk", "MuseTalk", "manual",
             ("lip_sync",), "manual_only", "local_hardware", None,
             "review_required", "Candidate; local runtime and model license must be verified."),
    Provider("gemini-text", "Google Gemini Text", "Configured Gemini text model", "api",
             ("storyboard", "episode_ideas"), "unknown_blocked", "api_free_tier_attestation", None,
             "account_dependent", "Requires fresh per-model $0 quota evidence; no automatic model fallback."),
    Provider("gemini-image", "Google Gemini Image", "Configured Gemini image model", "api",
             ("text_to_image",), "unknown_blocked", "api_free_tier_attestation", None,
             "account_dependent", "Requires fresh per-model $0 quota evidence; no automatic provider fallback."),
    Provider("gemini-tts", "Google Gemini TTS", "Configured Gemini TTS model", "api",
             ("text_to_speech",), "unknown_blocked", "api_free_tier_attestation", None,
             "account_dependent", "Requires fresh per-model $0 quota evidence; no automatic model fallback."),
    Provider("gemini-lyria", "Google Lyria", "Lyria music model", "api",
             ("music_generation",), "unknown_blocked", "api_free_tier_attestation", None,
             "account_dependent", "Requires separate current $0 quota evidence before music generation."),
    Provider("gemini-omni", "Google Gemini Omni Video", "Omni video model", "api",
             ("text_to_video", "image_to_video"), "unknown_blocked", "api_free_tier_attestation", None,
             "account_dependent", "Requires separate current $0 quota evidence before video generation."),
    Provider("pollinations-image", "Pollinations", "Image generation API", "api",
             ("text_to_image",), "unknown_blocked", "service_quota_attestation", None,
             "terms_review_required", "No automatic fallback; use only with current verified zero-cost service allowance."),
    Provider("remotion", "Remotion", "Existing Remotion render workflow", "utility",
             ("composition", "render"), "unknown_blocked", "github_actions_minutes", None,
             "review_required", "Existing render workflow; free Actions capacity and runtime must be verified."),
    Provider("cartoon-engine", "Internal Cartoon Engine", "Existing 2D scene renderer", "utility",
             ("scene_animation", "render"), "unknown_blocked", "github_actions_minutes", None,
             "review_required", "Existing renderer; workflow minutes and artifact storage are not assumed free."),
    Provider("google-flow", "Google Flow", "Flow web product", "manual",
             ("text_to_video", "image_to_video"), "manual_only", "web_credits", None,
             "account_dependent", "Web product only in this registry; no server API entitlement is assumed."),
    Provider("invideo-editor", "Invideo editor", "Invideo timeline editor/export", "manual",
             ("timeline_edit", "composition", "export"), "manual_only", "web_credits", None,
             "account_dependent", "Timeline editing/export can be used as a manual finishing step; AI video generation consumes account credits. No backend API adapter is configured."),
    Provider("higgsfield-connector", "Higgsfield ChatGPT connector", "Genjutsu and hosted video models", "manual",
             ("motion_transfer", "text_to_video", "image_to_video"), "manual_only", "connector_free_gens_or_credits", None,
             "account_dependent", "A limited free Genjutsu trial is visible in the connector; other hosted generations use credits. Connector tools are not a server API for this app."),
    Provider("google-veo", "Google Veo", "Veo API", "api",
             ("text_to_video", "image_to_video"), "unknown_blocked", "api_billing", None,
             "account_dependent", "Blocked until exact account has verified $0 API quota."),
    Provider("kling", "Kling", "Kling API", "api",
             ("text_to_video", "image_to_video"), "unknown_blocked", "api_balance", None,
             "account_dependent", "Website plan does not establish free API balance."),
    Provider("runway", "Runway", "Runway API", "api",
             ("text_to_video", "image_to_video", "video_to_video"), "unknown_blocked", "api_credits", None,
             "account_dependent", "API credits and website credits are distinct."),
    Provider("pixverse", "PixVerse", "PixVerse API", "api",
             ("text_to_video", "image_to_video"), "unknown_blocked", "api_credits", None,
             "account_dependent", "Blocked until current API balance proves a zero-cost allowance."),
    Provider("pika", "Pika", "Pika API", "api",
             ("text_to_video", "image_to_video"), "unknown_blocked", "api_plan", None,
             "account_dependent", "A web plan is not proof of API entitlement."),
    Provider("luma", "Luma Dream Machine", "Luma API", "api",
             ("text_to_video", "image_to_video"), "unknown_blocked", "api_usage", None,
             "account_dependent", "Blocked until current API entitlement and zero cost are verified."),
    Provider("higgsfield-api", "Higgsfield API", "Higgsfield API", "api",
             ("text_to_video", "image_to_video"), "paid_blocked", "prepaid_api_balance", None,
             "account_dependent", "ChatGPT connector or website credits do not transfer to this API."),
    Provider("sora", "Sora", "Availability to be verified", "manual",
             ("text_to_video",), "unknown_blocked", "unknown", None,
             "unknown", "Do not assume a public server API or free quota."),
    Provider("seedance", "Seedance", "Availability to be verified", "manual",
             ("text_to_video", "image_to_video"), "unknown_blocked", "unknown", None,
             "unknown", "Candidate; official API and account entitlement not verified."),
    Provider("hailuo", "Hailuo / MiniMax", "Video API", "api",
             ("text_to_video", "image_to_video"), "unknown_blocked", "api_balance", None,
             "account_dependent", "Candidate; API quota and zero-cost entitlement not verified."),
    Provider("kaggle-gpu", "Kaggle Free GPU", "Kaggle GPU runtime", "kaggle",
             ("image_to_video", "video_generation"), "unknown_blocked", "kaggle_gpu_quota", None,
             "review_required", "GPU jobs require a fresh account-level free quota attestation before dataset upload or kernel launch."),
    Provider("github-actions", "GitHub Actions", "GitHub-hosted runners", "api",
             ("render", "workflow_dispatch"), "unknown_blocked", "github_actions_minutes", None,
             "review_required", "Cloud render dispatch is blocked unless current free runner minutes are attested."),
    Provider("ffmpeg", "FFmpeg", "FFmpeg", "utility",
             ("assemble", "transcode", "audio_mix", "subtitles"), "ready_free", "bundled_binary", 0.0,
             "not_applicable", "Installed in the Docker image; utility only, not an AI generator."),
    Provider("piper-he-noa", "Piper Hebrew Noa", "thewh1teagle/piper-he-noa", "local",
             ("text_to_speech",), "unknown_blocked", "local_compute", 0.0,
             "cc-by-4.0", "Integrated local Hebrew narrator for the Kaggle path. Single narrator voice; attribution required; quality and runtime benchmark still pending."),
    Provider("master-reference-reuse", "Master character reference reuse", "assets/world_kids_character_master.jpg", "local",
             ("character_keyframe", "image_to_video_reference"), "ready_free", "local_compute", 0.0,
             "project_asset", "Default character keyframe path; local crop and color grade only, no image API call."),
    Provider("procedural-environment", "Procedural meadow backgrounds", "app/pipeline.py", "local",
             ("environment_keyframe", "image_to_video_reference"), "ready_free", "local_compute", 0.0,
             "project_code", "Default character-free environment keyframes drawn locally with Pillow; no external image API call."),
    Provider("cartoon-tv-engine", "Internal Cartoon TV Engine", "app/cartoon_engine.py", "local",
             ("character_animation", "lip_sync", "scene_render"), "ready_free", "local_compute", 0.0,
             "project_code", "Existing CPU-based 2D character animation and lip-sync path in the app; no hosted video API required."),
    Provider("hyperframes", "HyperFrames", "HyperFrames", "manual",
             ("composition", "motion_graphics"), "manual_only", "local_runtime", None,
             "review_required", "Composition layer; not a generative video model."),
    Provider("whisper", "Whisper", "Whisper", "manual",
             ("transcription", "subtitles"), "manual_only", "local_compute", None,
             "model_dependent", "Not configured as a production worker."),
    Provider("edge-tts", "Edge TTS", "Edge TTS", "manual",
             ("text_to_speech",), "manual_only", "service_terms", None,
             "terms_review_required", "Not enabled for automated production."),
)

PROVIDERS_BY_ID = {provider.provider_id: provider for provider in _PROVIDERS}
MAX_QUOTA_AGE = timedelta(minutes=30)


def list_providers() -> list[dict]:
    return [provider.public_dict() for provider in _PROVIDERS]


def get_provider(provider_id: str) -> Provider | None:
    return PROVIDERS_BY_ID.get(provider_id)


def evaluate_execution(
    provider_id: str,
    task: str,
    *,
    quota: QuotaEvidence | None,
    license_approved: bool,
    now: datetime | None = None,
) -> PolicyDecision:
    """Fail closed: missing, stale, untrusted or non-zero evidence always denies."""
    provider = get_provider(provider_id)
    if provider is None:
        return PolicyDecision(False, provider_id, task, ("הספק אינו מוכר במרשם.",))

    reasons: list[str] = []
    if task not in provider.tasks:
        reasons.append("הספק אינו תומך בפעולה המבוקשת.")
    if provider.adapter_type in ("manual", "utility"):
        reasons.append("לספק אין מתאם ביצוע אוטומטי למשימה זו.")
    if provider.status not in ("ready_free", "limited_free"):
        reasons.append(f"סטטוס הספק חוסם ביצוע: {provider.status}.")
    if provider.cost_usd != 0.0:
        reasons.append("לא אומתה עלות אפס לספק ולפעולה.")
    requires_external_quota = provider.entitlement_type not in ("local_compute", "bundled_binary")
    if requires_external_quota:
        if quota is None:
            reasons.append("חסרה ראיית מכסה עדכנית ממקור שרת מהימן.")
        else:
            current = now or datetime.now(timezone.utc)
            checked = quota.checked_at
            if checked.tzinfo is None:
                checked = checked.replace(tzinfo=timezone.utc)
            if not quota.verified or not quota.source.strip():
                reasons.append("ראיית המכסה אינה מאומתת או חסר מקור.")
            if current - checked > MAX_QUOTA_AGE or checked > current + timedelta(minutes=2):
                reasons.append("ראיית המכסה אינה עדכנית.")
            if quota.remaining_units <= 0:
                reasons.append("לא נותרה מכסה זמינה.")
            if quota.cost_per_unit_usd != 0.0:
                reasons.append("הפעולה אינה חינמית לפי נתוני העלות.")
            if quota.entitlement != provider.entitlement_type:
                reasons.append("סוג ההרשאה אינו תואם לספק.")
    if not license_approved:
        reasons.append("לא קיים אישור רישיון מפורש לשימוש המבוקש.")
    return PolicyDecision(not reasons, provider_id, task, tuple(reasons))


def may_retry_submission(state: SubmissionState) -> bool:
    """Only a confirmed non-submission may be retried; unknown is never retried."""
    return state == "not_submitted"
