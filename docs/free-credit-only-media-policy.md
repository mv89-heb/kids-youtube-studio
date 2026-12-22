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
