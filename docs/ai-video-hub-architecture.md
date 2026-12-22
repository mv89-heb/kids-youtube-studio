# AI Video Hub — Architecture and Delivery Plan

**Status:** Blueprint only. No providers are enabled, no generations submitted, no credits consumed, no Render settings changed and no videos published.

## 1. Product goal
Build one provider-neutral production hub for original Hebrew children's content (ages 3–6), supporting Shorts/Reels and long-form episodes. It orchestrates story planning, scene generation, narration, animation, editing, quality checks, rights checks and optional YouTube upload. Provider catalog coverage is distinct from execution eligibility: not every web product has an automatable API.

## 2. Non-negotiable $0 policy
Hard monetary ceiling: **USD 0.00**.
A provider call is denied unless a supported documented API or local route exists for the exact operation; account-specific entitlement for that route is verified; current quota is confirmed by an authoritative source; expected monetary cost is explicitly zero; and model/output license permits intended distribution. Unknown means blocked. A stale snapshot, marketing page, configured API key or free website plan is not proof. Never buy credits, upgrade, start trials, enter a card or use paid fallback. Never retry ambiguous submissions automatically.

## 3. System topology
- Render / FastAPI: authenticated control plane, UI, registry, policy decisions, job orchestration and status. No GPU inference on Render Free.
- Windows worker: optional local FFmpeg, HyperFrames, Whisper and Edge TTS worker, only while paired and online.
- Kaggle worker: isolated GPU execution for open-weight models only while current free quota is verified.
- Provider adapters: capability discovery, quota preflight, submission, polling, cancellation where supported, output retrieval and usage evidence.
- Media assembly: FFmpeg plus optional HyperFrames compositions; normalize frame rate, dimensions, audio, subtitles and transitions.
- Persistence: durable job/scene records, idempotency keys, checkpoints and artifact manifests; do not rely on in-memory job state for long renders.

## 4. Provider registry schema
Each provider/model entry includes provider/model identifiers, official docs, adapter type (local/API/manual), supported tasks, input/reference modes, verified duration/resolution limits, entitlement type (local compute/API credits/web credits/subscription/unknown), quota source, last verification time, remaining quota, expected monetary cost, license, commercial-use status, attribution/disclosure rules, status and evidence.

Allowed statuses: ready_free, limited_free, manual_only, paid_blocked, unknown_blocked, license_blocked, unsupported.

## 5. Initial provider catalog

| Tool / model family | Intended role | Initial disposition |
|---|---|---|
| Existing Kaggle + LTX-Video 0.9.5 | Image-to-video baseline | Existing route; re-check quota and license per run |
| Wan 2.2 | Open-weight text/image-to-video | Candidate; benchmark on Kaggle first |
| HunyuanVideo / I2V | Open-weight generation | Candidate; hardware/runtime/license review |
| CogVideoX | Open-weight generation | Candidate; verify model/license/runtime |
| Mochi | Open-weight generation | Candidate; verify model/license/runtime |
| SkyReels | Open-weight generation | Candidate; verify model/license/runtime |
| Open-Sora | Research/open model | Candidate; verify model/license/runtime |
| ComfyUI | Local workflow orchestration | Local/manual until worker validated |
| AnimateDiff | Local animation | Candidate; compatibility and license review |
| LivePortrait / MuseTalk | Character animation/lip-sync | Candidate; consent and license review |
| HyperFrames | Programmatic composition | Local assembly tool, not a generative model |
| FFmpeg | Transcode, mix, concatenate | Assembly utility |
| Whisper | Speech recognition/subtitles | Utility; model license review |
| Edge TTS | Narration utility | Evaluate service terms and reliability |
| Google Flow | Web generation | Manual-only until server API verified |
| Google Veo | Cloud generation | Paid/unknown entitlement; blocked |
| Kling | Cloud generation | Paid/unknown entitlement; blocked |
| Runway | Cloud generation | Paid/unknown entitlement; blocked |
| PixVerse | Cloud generation | Paid/unknown entitlement; blocked |
| Pika | Cloud generation | Paid/unknown entitlement; blocked |
| Luma Dream Machine | Cloud generation | Paid/unknown entitlement; blocked |
| Higgsfield API | Cloud generation | Paid API balance; blocked |
| Higgsfield ChatGPT connector | User-initiated ChatGPT workflow | Not a Render API adapter |
| Seedance, Hailuo/MiniMax and emerging tools | Discovery candidates | Unknown until docs/API/$0 entitlement verified |
| Sora | Availability candidate | Do not assume public API or free quota |

This is a roadmap, not a claim that all candidates have compatible APIs, free quota or commercial-use rights. Revalidate official documentation and the actual account before implementation.

## 6. Routing policy
Route per scene. Reuse completed rights-cleared artifacts first. Prefer verified local/open-weight routes on free compute. Use an API only with a current authoritative $0 entitlement for that exact operation. Otherwise pause the scene with a clear reason. Consider character consistency, motion, reference support, duration, aspect ratio, language/audio, safety, license, compute, runtime, quota and quality. A provider may be eligible for image-to-video but blocked for text-to-video.

## 7. Long-form architecture
Target profiles (not promises): Shorts/Reels 15–60 sec; short episode 3–5 min; medium 8–10 min; long 15–20 min; extended compilation 30 min.
Use scene chunks with duration budgets, continuity references, stable character references, narration segments, subtitle timing and checkpoints. Store each scene prompt, seed if supported, provider/model, output checksum, license evidence and status. Resume at the first incomplete scene; never regenerate completed scenes by default.
Validate clips, normalize, assemble in deterministic order, align narration/captions, mix only rights-cleared audio, render preview, run QC, then final render. Long-form is not production-ready until 8–10, 15–20 and 30-minute profiles pass runtime, GPU, disk, recovery, sync and continuity tests. Current Kaggle runner exposes 3/4/5-minute duration choices; longer end-to-end support must not be claimed yet.

## 8. Quality, safety and rights
- Original characters/stories only; no copyrighted character imitation or unlicensed footage.
- Validate age suitability, Hebrew RTL subtitles, narration clarity, audio peaks, scene continuity, corruption, black/frozen frames, duplicate scenes and visual artifacts.
- Keep per-asset provenance: source, creator/provider, model version, license, retrieval date, commercial rights, attribution and AI disclosure.
- Music remains disabled unless the exact track and commercial-use rights are documented.
- Upload remains private by default and blocked unless the existing rights manifest is explicitly approved. Public publishing remains separately gated.

## 9. Implementation phases
1. Baseline and safeguards: inspect pipeline, tests, deployment, entitlements and rights manifest. No generation.
2. Registry and policy engine: typed provider registry, capabilities, evidence, quota snapshots, cost/license gates and deterministic router.
3. Durable orchestration: persistent jobs/scenes/checkpoints, idempotency and safe resume.
4. Worker protocol: authenticated job leasing and artifact exchange for Windows and Kaggle.
5. Assembly and long-form: HyperFrames/FFmpeg, chunking and duration profiles behind disabled flags.
6. Open-model benchmark: compare LTX with Wan 2.2 first, only if compute, license and free quota permit.
7. Cloud adapters: only after official API, credentials, account-specific $0 entitlement, quota endpoint and license are verified.
8. Production rollout: canary, quality review, private upload test, recovery test and owner approval before public publishing.

## 10. Acceptance criteria
- Every provider call passes a tested $0 policy gate.
- No paid provider can be invoked when free capacity is missing/unknown.
- Unknown or stale quota blocks generation.
- Ambiguous submissions are not retried automatically.
- Every output has provenance, license and rights metadata.
- Jobs survive process restart and resume without duplicating completed scenes.
- Existing LTX route remains usable while new adapters are disabled.
- Long-form profiles remain experimental until measured acceptance tests pass.
- Existing auth, rights gates, YouTube privacy defaults and published content remain unchanged.

## Immediate next engineering task
Implement Phase 1 only: provider registry, policy engine and unit tests. Do not yet integrate external APIs, consume credits, run video generation, change Render environment variables or alter publishing behavior.
