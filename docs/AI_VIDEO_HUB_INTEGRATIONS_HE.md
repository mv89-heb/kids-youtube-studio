# AI Video Hub — Integration and Routing Contract

Updated: 2026-12-22

## Policy

The project may connect to many providers, but may execute a provider only when all of these are true:

1. A maintained, tested adapter exists (API, MCP server, local runtime, or CLI).
2. The exact model and account have a fresh (maximum 30 minutes) quota attestation.
3. The exact operation has a monetary cost of exactly USD 0.00.
4. The remaining free-credit balance is positive.
5. The model, checkpoint, assets, voices and intended distribution have approved licenses.
6. The adapter's authentication and output handling have been security-reviewed.

A signup bonus is a finite trial balance, not a recurring free tier. Website credits do not imply API credits. A model being open-weight does not mean inference is free: GPU time, storage and runtime limits still matter.

## Provider classes

- **Local runtime:** LTX-2.5, Wan, CogVideoX, HunyuanVideo, Mochi and SkyReels. Candidate only until the exact checkpoint, hardware, runtime and license pass review.
- **API / MCP:** Kling, Runway, Veo, Higgsfield, Treza, Creative Claw and Adobe Firefly. Each requires a real server-side adapter and a separate zero-cost entitlement check. ChatGPT/Claude connectors are not automatically callable from the Render backend.
- **Desktop / web UI:** ChatCut, Eddie, DaVinci Resolve and Google Flow. These are not unattended server providers without a supported headless integration.
- **Composition:** FFmpeg and the existing internal renderer assemble and animate approved assets; they are not interchangeable with generative video models.

## Router behavior

`app/video_hub_integrations.py` maintains the inventory and ranks providers by scene intent. Character-action scenes prefer image-conditioned local engines; environment B-roll prefers text-to-video local engines. The preview endpoint never starts generation and never accepts quota evidence from the browser. No eligible route is returned until trusted server-side evidence and a released adapter exist.

## Current model and API caveats

- LTX-Video v0.9.x is legacy; the upstream project identifies LTX-2.5 as the newer model family. The project must benchmark migration before replacing its existing LTX-0.9.5 workflow. See https://github.com/Lightricks/LTX-Video and https://github.com/Lightricks/LTX-2.
- Runway Dev bills API generation in credits. Current official pricing lists per-second charges for models including Kling and Veo, so those routes remain blocked unless a separate, verifiable $0 entitlement is available. See https://docs.dev.runwayml.com/guides/pricing/ and https://dev.runway.com/pricing.
- MCP is a transport/integration protocol, not a subsidy or free-credit mechanism.

## Rollout

1. Inventory and preview only (this change).
2. Verify each candidate's official API/MCP contract, account quota and license.
3. Implement one adapter at a time behind the same execution interface.
4. Run a dry-run, then a three-scene internal smoke test with upload disabled.
5. Enable long-form rendering only after successful hardware and quality benchmarks.

YouTube upload and publishing remain disabled for these tests.
