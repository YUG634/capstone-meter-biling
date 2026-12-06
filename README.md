Usage Metering & Billing Engine
===============================

FastAPI application for metered API usage, token usage, Stripe Checkout subscriptions, and Stripe webhook synchronization.

Architecture
------------

```text
Client
  |
  +--> POST /v1/billable-action --> MeterService --> SQLite usage_events
  |                                      |
  |                                      +--> UsageAlert (80% / 100%)
  |
  +--> GET /usage ----------------> Current plan and usage totals
  |
  +--> POST /billing/checkout ------> Stripe Checkout
                                         |
                                         v
                                    Stripe CLI/API
                                         |
                                         v
  POST /webhooks/stripe <---------- signed webhook event
```

Run
---

1. Copy `.env.example` to `.env`.
2. Set `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, and `STRIPE_PRO_PRICE_ID`.
3. Install dependencies:

```powershell
python -m pip install -r requirements.txt
```

4. Seed demo plans and tenants:

```powershell
python -m app.seed
```

5. Start the API:

```powershell
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Stripe CLI
----------

Install the Stripe CLI, then forward test-mode events without a public URL:

```powershell
stripe listen --forward-to http://127.0.0.1:8000/webhooks/stripe
```

Copy the printed `whsec_...` value into `STRIPE_WEBHOOK_SECRET`, restart uvicorn, and set a test-mode `price_...` ID in `STRIPE_PRO_PRICE_ID`.

Endpoints
---------

- `POST /v1/billable-action`
- `GET /usage`
- `POST /billing/checkout`
- `POST /webhooks/stripe`

Seeded tenants
--------------

- `tenant_free_demo`: Free plan
- `tenant_pro_demo`: Pro plan

Limitations
-----------

- SQLite is suitable for local/demo use, not horizontal production concurrency.
- Stripe payment and Checkout activity must be run in test mode.
- Usage alert delivery is a logged database-backed alert record; no external email, SMS, or push provider is configured.