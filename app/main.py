import os
from datetime import datetime, timezone

import stripe
from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import SessionLocal, engine, get_db
from app.models import (
    Base, Plan, ProcessedWebhookEvent, Subscription, Tenant, UsageAlert, UsageEvent,
)
from app.services.meter_service import MeterService, QuotaExceededError, TokenCounts

Base.metadata.create_all(bind=engine)
app = FastAPI(title="Usage Metering & Billing Engine")

stripe.api_key = os.getenv("STRIPE_SECRET_KEY", "")
STRIPE_WEBHOOK_SECRET = os.getenv("STRIPE_WEBHOOK_SECRET", "")
STRIPE_PRO_PRICE_ID = os.getenv("STRIPE_PRO_PRICE_ID", "")


class TokenPayload(BaseModel):
    input_tokens: int = Field(default=0, ge=0)
    cached_input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    reasoning_tokens: int = Field(default=0, ge=0)


class BillableActionRequest(BaseModel):
    tenant_id: str = Field(..., min_length=1)
    usage_type: str = Field(..., pattern="^(api_calls|tokens)$")
    api_calls: int = Field(default=1, ge=0)
    tokens: TokenPayload | None = None


class CheckoutRequest(BaseModel):
    tenant_id: str = Field(..., min_length=1)
    success_url: str = "http://127.0.0.1:8000/docs?checkout=success"
    cancel_url: str = "http://127.0.0.1:8000/docs?checkout=cancel"


def dispatch_usage_alert(tenant_id: str, usage_type: str, used_before: int,
                         used_after: int, limit: int) -> None:
    if limit <= 0:
        return
    billing_month = datetime.now(timezone.utc).strftime("%Y-%m")
    db = SessionLocal()
    try:
        for label, ratio in (("80%", 0.80), ("100%", 1.00)):
            if used_before / limit < ratio <= used_after / limit:
                existing = db.scalar(select(UsageAlert).where(
                    UsageAlert.tenant_id == tenant_id,
                    UsageAlert.usage_type == usage_type,
                    UsageAlert.billing_month == billing_month,
                    UsageAlert.threshold == label,
                ))
                if not existing:
                    db.add(UsageAlert(
                        tenant_id=tenant_id, usage_type=usage_type,
                        billing_month=billing_month, threshold=label,
                        used=used_after, limit=limit,
                    ))
                    print(f"USAGE ALERT {label}: tenant={tenant_id} type={usage_type} "
                          f"used={used_after} limit={limit}")
        db.commit()
    finally:
        db.close()


@app.post("/v1/billable-action")
def billable_action(body: BillableActionRequest,
                    background_tasks: BackgroundTasks,
                    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
                    db: Session = Depends(get_db)):
    if not idempotency_key or not idempotency_key.strip():
        raise HTTPException(400, "Missing required Idempotency-Key header.")
    token_counts = (TokenCounts(
        input_tokens=body.tokens.input_tokens,
        cached_input_tokens=body.tokens.cached_input_tokens,
        output_tokens=body.tokens.output_tokens,
        reasoning_tokens=body.tokens.reasoning_tokens,
    ) if body.tokens else None)
    try:
        result, replayed = MeterService(db).record(
            tenant_id=body.tenant_id,
            idempotency_key=idempotency_key.strip(),
            usage_type=body.usage_type,
            api_calls=body.api_calls,
            tokens=token_counts,
        )
        if not replayed:
            used_after = int(result["used_after"])
            quantity = int(result["quantity"])
            background_tasks.add_task(
                dispatch_usage_alert, body.tenant_id, body.usage_type,
                used_after - quantity, used_after, int(result["limit"]),
            )
        return JSONResponse(
            status_code=200,
            content={"replayed": replayed, **result},
        )
    except QuotaExceededError as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": exc.code,
                "message": exc.message,
                "details": exc.details,
            },
        )


@app.get("/usage")
def get_usage(tenant_id: str = Query(..., min_length=1),
              db: Session = Depends(get_db)):
    tenant = db.get(Tenant, tenant_id)
    if not tenant:
        raise HTTPException(404, "Tenant not found.")
    sub = db.scalar(
        select(Subscription).where(Subscription.tenant_id == tenant_id)
        .order_by(Subscription.updated_at.desc())
    )
    plan = db.get(Plan, sub.plan_id) if sub else None
    if not plan:
        raise HTTPException(400, "Plan not configured for tenant.")
    meter = MeterService(db)
    total_cost = int(db.scalar(
        select(func.coalesce(func.sum(UsageEvent.cost_micros), 0))
        .where(UsageEvent.tenant_id == tenant_id)
    ) or 0)
    return {
        "tenant_id": tenant_id, "plan_id": plan.id,
        "subscription_status": sub.status,
        "api_calls": {
            "used": meter.current_month_usage(tenant_id, "api_calls"),
            "limit": plan.monthly_api_calls_limit,
        },
        "tokens": {
            "used": meter.current_month_usage(tenant_id, "tokens"),
            "limit": plan.monthly_tokens_limit,
        },
        "cost_micros": total_cost,
    }


def _sync_tenant_plan(db: Session, tenant_id: str | None,
                      stripe_customer_id: str | None,
                      stripe_subscription_id: str | None,
                      plan_id: str, status: str) -> None:
    tenant = db.get(Tenant, tenant_id) if tenant_id else None
    if not tenant and stripe_customer_id:
        tenant = db.scalar(select(Tenant).where(
            Tenant.stripe_customer_id == stripe_customer_id))
    if not tenant:
        return
    if stripe_customer_id and not tenant.stripe_customer_id:
        tenant.stripe_customer_id = stripe_customer_id
    sub = None
    if stripe_subscription_id:
        sub = db.scalar(select(Subscription).where(
            Subscription.stripe_subscription_id == stripe_subscription_id))
    if not sub:
        sub = db.scalar(
            select(Subscription).where(Subscription.tenant_id == tenant.id)
            .order_by(Subscription.updated_at.desc())
        )
    if sub:
        sub.plan_id, sub.status = plan_id, status
        if stripe_subscription_id:
            sub.stripe_subscription_id = stripe_subscription_id
    else:
        db.add(Subscription(
            id=f"sub_{tenant.id}", tenant_id=tenant.id, plan_id=plan_id,
            status=status, stripe_subscription_id=stripe_subscription_id,
        ))


def _stripe_id(value):
    if isinstance(value, dict):
        return value.get("id")
    if isinstance(value, str):
        return value
    return getattr(value, "id", None) if value is not None else None


def _stripe_data_dict(value):
    if hasattr(value, "to_dict"):
        return value.to_dict()
    if isinstance(value, dict):
        return value
    try:
        return dict(value)
    except (TypeError, ValueError):
        return {}


@app.post("/billing/checkout")
def create_checkout_session(body: CheckoutRequest, db: Session = Depends(get_db)):
    if not stripe.api_key or not STRIPE_PRO_PRICE_ID:
        raise HTTPException(500, "Stripe test keys or STRIPE_PRO_PRICE_ID not configured.")
    tenant = db.get(Tenant, body.tenant_id)
    if not tenant:
        raise HTTPException(404, "Tenant not found.")
    try:
        session = stripe.checkout.Session.create(
            mode="subscription",
            line_items=[{"price": STRIPE_PRO_PRICE_ID, "quantity": 1}],
            success_url=body.success_url,
            cancel_url=body.cancel_url,
            customer=tenant.stripe_customer_id or None,
            client_reference_id=tenant.id,
            metadata={"tenant_id": tenant.id, "target_plan_id": "pro"},
            subscription_data={"metadata": {
                "tenant_id": tenant.id, "target_plan_id": "pro",
            }},
        )
    except Exception as exc:
        raise HTTPException(502, f"Stripe checkout failed: {exc}")
    return {"checkout_session_id": session.id, "checkout_url": session.url}


@app.post("/webhooks/stripe")
async def stripe_webhook(request: Request,
                         stripe_signature: str | None = Header(default=None, alias="Stripe-Signature"),
                         db: Session = Depends(get_db)):
    raw_body = await request.body()
    if not STRIPE_WEBHOOK_SECRET or not stripe_signature:
        raise HTTPException(400, "Missing Stripe signature.")
    try:
        event = stripe.Webhook.construct_event(
            raw_body, stripe_signature, STRIPE_WEBHOOK_SECRET,
        )
    except Exception as exc:
        raise HTTPException(400, f"Invalid signature: {exc}")

    event_id = event["id"]
    event_type = event["type"]
    data_obj = _stripe_data_dict(event["data"]["object"])
    if db.get(ProcessedWebhookEvent, event_id):
        return {"status": "duplicate_ignored", "event_id": event_id}

    metadata = data_obj.get("metadata") or {}
    tenant_id = metadata.get("tenant_id") or data_obj.get("client_reference_id")
    customer_id = _stripe_id(data_obj.get("customer"))
    subscription_id = _stripe_id(
        data_obj.get("subscription")
        or (data_obj.get("id") if str(data_obj.get("id", "")).startswith("sub_") else None)
    )
    if event_type == "checkout.session.completed":
        _sync_tenant_plan(db, tenant_id, customer_id, subscription_id,
                          metadata.get("target_plan_id", "pro"), "active")
    elif event_type == "customer.subscription.updated":
        sub_status = data_obj.get("status", "active")
        status = "active" if sub_status in ("active", "trialing") else sub_status
        plan_id = metadata.get("target_plan_id", "pro") if status == "active" else "free"
        _sync_tenant_plan(db, tenant_id, customer_id, subscription_id, plan_id, status)
    elif event_type == "customer.subscription.deleted":
        _sync_tenant_plan(db, tenant_id, customer_id, subscription_id, "free", "active")

    db.add(ProcessedWebhookEvent(stripe_event_id=event_id, event_type=event_type))
    db.commit()
    return {"status": "processed", "event_id": event_id, "event_type": event_type}