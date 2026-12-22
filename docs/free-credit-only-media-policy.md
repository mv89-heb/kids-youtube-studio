# Free-credit-only media generation policy

## Non-negotiable budget rule

The studio must never purchase credits, start a paid subscription, upgrade a plan, or silently fall back to a paid provider. A failed or unavailable free provider must stop that scene or place it in a waiting state.

## What counts as an available free allowance

A provider is eligible only when its supported API or an explicitly verified account entitlement confirms that the current operation can be completed at zero additional monetary cost. A website's visible free credits are not automatically API credits. A free website allowance must not be treated as an API entitlement.

Do not infer remaining quota from a previous check, a configured number, a marketing page, or a stale cache. If the provider cannot expose a trustworthy current allowance, mark it `unknown` and do not submit a generation request automatically.

## Routing order

1. Reuse an already-rendered and rights-cleared scene where possible.
2. Use a provider only when its zero-cost entitlement and API route are both verified for the requested operation.
3. Prefer local/open-source rendering on the available free compute when the hardware and runtime are suitable.
4. If no verified free route is available, pause and report which scene is waiting. Never fall back to a paid route.

## Credit and cost safeguards

- Set all paid-capable video generation features to opt-in, not default.
- Require a zero-cost preflight before every provider submission.
- Do not retry an ambiguous submission automatically; the first request may already have consumed credits.
- Record provider, model, entitlement source, preflight time, expected credit use, job ID, and final status without recording secrets.
- Keep a hard monetary ceiling of USD 0.00. A provider response that does not explicitly confirm zero monetary cost is a denial.
- Never store provider passwords, session cookies, or API keys in source control.

## Current account evidence (2026-12-22)

The connected Higgsfield account balance lookup reported:
- 10 account credits remaining.
- Free plan.
- One free generation remaining for the listed motion-control / replace-object operations at up to 720p and 30 seconds.
- A 150-credit limited free-trial offer is eligible but still pending; it is not counted as active allowance.

This is an account snapshot, not a promise that the allowance remains available later. Do not assume that Higgsfield's ChatGPT integration exposes an API that the deployed studio can call. Do not consume credits during a balance check.

## Provider integration status

Google Flow, PixVerse, Runway, Pika, and Higgsfield website credits must not be represented as connected to the studio unless an official supported API, credentials, zero-cost API entitlement, and a successful non-billable test are verified. Browser-only credits and API credits are separate unless the provider explicitly documents otherwise.

The existing Gemini-based pipeline also needs an explicit free-tier / billing preflight before optional video or music generation can be enabled in unattended production. A configured API key alone is not proof of a zero-cost quota.


## Verified provider matrix (2026-12-22)

| Provider / route | Official integration and billing evidence | Studio decision |
|---|---|---|
| Google Flow | Flow is a credit-consuming web product. Google's help page says generated media through Flow Tools uses Flow credits. No supported public Flow API for server-side generation was verified. | Do not automate through browser sessions or treat Flow credits as API credits. |
| Gemini API | The studio already uses Gemini for story, image and TTS stages. The configured API key does not reveal the account's billing tier or remaining free quota. Google Cloud publishes non-zero Veo generation rates; do not treat Gemini text/image/TTS quota as Veo video credits. | Keep existing text/image/TTS stages subject to account-side free-tier verification. No Veo video generation enabled. |
| PixVerse API | PixVerse publishes an official server-side API and a credit-based price table; its balance endpoint is account-specific. No zero-cost API balance for this account has been verified. | Disabled until an account balance and zero-cost entitlement are independently verified. |
| Runway API | Runway documents a public API with usage-based credit billing. Its help center explicitly says web-app credits and API credits are separate. | Disabled; web-app free credits cannot be used as API credits. |
| Pika API | Available API documentation requires a separate API plan. No free API entitlement is verified. | Disabled. |
| Higgsfield API | Higgsfield states that its API is separate from the website plan and uses a prepaid USD balance; the published minimum top-up is $5. | Disabled; never create/fund an API balance under the $0 policy. |
| Higgsfield ChatGPT connector | Current read-only account check: 10 website credits, one free generation for motion-control / replace-object operations (up to 720p and 30 seconds), and a pending trial offer. The connector's free generation is not an API entitlement for the Render service. | Do not count it as an automated studio provider. It remains available only inside the connected ChatGPT workflow. |
| Wan2.2 open weights | The official Wan2.2 repository publishes model weights under Apache 2.0 and supports image-to-video / text-to-video. Running it still requires suitable compute. | Candidate for a future Kaggle GPU adapter; not yet integrated or benchmarked in this repository. |
| Existing Kaggle + LTX-Video | The repository already contains an image-to-video workflow using Kaggle GPU and LTX-Video 0.9.5. Kaggle documents a weekly GPU quota of up to 30 hours (sometimes higher depending on demand), not a guaranteed fixed allocation. | Existing free-compute route; use only after checking current Kaggle quota and successful workflow readiness. |

### License correction: LTX-Video 0.9.5

The LTX-Video 0.9.5 model is **not Apache 2.0**. Its model card links to the LTX Video 2B 0.9.5 **Open RAIL-M** license. That license allows commercial use subject to its use restrictions, including a requirement to clearly disclose AI-generated content when distributing outputs. Preserve the license and comply with its restrictions before publishing.

### Operational limit

The only provider-side generation path currently present in this repository is the Kaggle workflow running LTX-Video. It is not evidence that Flow, PixVerse, Runway, Pika, Higgsfield API, or Wan is connected. A new adapter must not be enabled until its API credentials, zero-cost entitlement, current quota, license, and non-billable preflight are all verified.