# Evidence

## Idempotency retry

Repeated `POST /v1/billable-action` requests with the same tenant and `Idempotency-Key` return `replayed: true`. A repeated event does not create a second `usage_events` row or increase usage.

## 429 / 402 boundaries

Requests exceeding an active plan's monthly API-call or token limit return HTTP 429 with `code: quota_exceeded`. Missing, inactive, or invalid subscriptions return the appropriate billing failure response (including HTTP 402 for an inactive subscription).

## Stripe test checkout and webhook

Use `POST /billing/checkout` with `tenant_free_demo`, complete the Checkout with a test card, and forward the resulting Stripe events to `/webhooks/stripe`. The usage response should then show `plan_id: pro` and a token limit of `5000000`.

## Forged signature

A `POST /webhooks/stripe` request with a fake `Stripe-Signature` returns HTTP 400 and does not create or change database records.

## Replay ignore

The same valid Stripe event ID submitted twice is recorded once in `processed_webhook_events`; the second submission returns `duplicate_ignored`.

## Token and cost rollups

Token usage is summed across API-call billing events and the response includes the combined cost in `cost_micros`. Input, cached input, output, and reasoning tokens are included in the event breakdown.