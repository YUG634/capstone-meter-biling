# Build Log

## AI assistance

AI assistance was used to build and verify the FastAPI structure, seed data, metering logic, Stripe endpoints, and submission documentation.

## Mistakes caught

- The initial `app/services/meter_service.py` was empty, so `app.main` could not import `MeterService`, `QuotaExceededError`, or `TokenCounts`. The implementation was restored in that module.
- `python app\seed.py` can fail to resolve the `app` package depending on interpreter invocation. Use `python -m app.seed`.
- Stripe webhook verification must consume the raw request body and a valid `Stripe-Signature`; parsing JSON before verification is not used.

## Changes made

- Added Stripe Checkout and signed Stripe webhook endpoints.
- Added Stripe event deduplication through `ProcessedWebhookEvent`.
- Added database-backed usage alerts for 80% and 100% thresholds.
- Updated the environment template, dependencies, run configuration, and evidence pack.