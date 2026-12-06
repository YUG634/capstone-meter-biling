import json
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Plan, Subscription, Tenant, UsageEvent


class QuotaExceededError(Exception):
    def __init__(self, status_code: int, code: str, message: str, details: dict):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details


@dataclass
class TokenCounts:
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.cached_input_tokens + self.output_tokens + self.reasoning_tokens


def calculate_cost_micros(plan: Plan, usage_type: str, api_calls: int = 0,
                          tokens: TokenCounts | None = None) -> tuple[int, dict]:
    if usage_type == "api_calls":
        cost = api_calls * plan.api_call_cost_micros
        return cost, {"api_calls": api_calls, "cost_micros": cost}

    t = tokens or TokenCounts()
    billable_output = t.output_tokens + t.reasoning_tokens
    fresh = t.input_tokens * plan.input_token_cost_micros_per_1m // 1_000_000
    cached = t.cached_input_tokens * plan.cached_input_token_cost_micros_per_1m // 1_000_000
    output = billable_output * plan.output_token_cost_micros_per_1m // 1_000_000
    total = fresh + cached + output
    breakdown = {
        "input_tokens": t.input_tokens,
        "cached_input_tokens": t.cached_input_tokens,
        "output_tokens": t.output_tokens,
        "reasoning_tokens": t.reasoning_tokens,
        "billable_output_tokens": billable_output,
        "fresh_input_cost_micros": fresh,
        "cached_input_cost_micros": cached,
        "output_and_reasoning_cost_micros": output,
        "cost_micros": total,
    }
    return total, breakdown


class MeterService:
    def __init__(self, db: Session):
        self.db = db

    def _month_start_utc(self) -> datetime:
        now = datetime.now(timezone.utc)
        return datetime(now.year, now.month, 1, tzinfo=timezone.utc)

    def current_month_usage(self, tenant_id: str, usage_type: str) -> int:
        total = self.db.scalar(
            select(func.coalesce(func.sum(UsageEvent.quantity), 0)).where(
                UsageEvent.tenant_id == tenant_id,
                UsageEvent.usage_type == usage_type,
                UsageEvent.created_at >= self._month_start_utc(),
            )
        )
        return int(total or 0)

    def record(self, tenant_id: str, idempotency_key: str, usage_type: str,
               api_calls: int = 1, tokens: TokenCounts | None = None) -> tuple[dict, bool]:
        existing = self.db.scalar(
            select(UsageEvent).where(
                UsageEvent.tenant_id == tenant_id,
                UsageEvent.idempotency_key == idempotency_key,
            )
        )
        if existing:
            return json.loads(existing.response_json), True

        tenant = self.db.get(Tenant, tenant_id)
        if not tenant:
            raise QuotaExceededError(404, "tenant_not_found",
                                     f"Tenant '{tenant_id}' does not exist.",
                                     {"tenant_id": tenant_id})

        sub = self.db.scalar(
            select(Subscription).where(Subscription.tenant_id == tenant_id)
            .order_by(Subscription.updated_at.desc())
        )
        if not sub or sub.status != "active":
            raise QuotaExceededError(402, "subscription_inactive",
                                     "Active subscription required.",
                                     {"tenant_id": tenant_id, "status": sub.status if sub else "none"})

        plan = self.db.get(Plan, sub.plan_id)
        if not plan:
            raise QuotaExceededError(402, "plan_not_found", "No valid plan assigned.",
                                     {"tenant_id": tenant_id})

        if usage_type == "api_calls":
            quantity, limit = api_calls, plan.monthly_api_calls_limit
        elif usage_type == "tokens":
            quantity = (tokens or TokenCounts()).total_tokens
            limit = plan.monthly_tokens_limit
        else:
            raise QuotaExceededError(400, "invalid_usage_type",
                                     "usage_type must be 'api_calls' or 'tokens'.",
                                     {"usage_type": usage_type})

        used = self.current_month_usage(tenant_id, usage_type)
        if used + quantity > limit:
            raise QuotaExceededError(
                429, "quota_exceeded",
                f"Monthly {usage_type} quota exceeded for plan '{plan.id}'.",
                {"plan_id": plan.id, "usage_type": usage_type, "used": used,
                 "requested": quantity, "limit": limit},
            )

        cost, breakdown = calculate_cost_micros(
            plan, usage_type, api_calls if usage_type == "api_calls" else 0,
            tokens if usage_type == "tokens" else None,
        )
        payload = {
            "status": "recorded", "tenant_id": tenant_id,
            "idempotency_key": idempotency_key, "usage_type": usage_type,
            "quantity": quantity, "cost_micros": cost, "breakdown": breakdown,
            "used_after": used + quantity, "limit": limit,
        }
        event = UsageEvent(
            tenant_id=tenant_id, idempotency_key=idempotency_key,
            usage_type=usage_type, quantity=quantity, cost_micros=cost,
            breakdown_json=json.dumps(breakdown), response_json=json.dumps(payload),
        )
        try:
            self.db.add(event)
            self.db.commit()
            self.db.refresh(event)
            payload["event_id"] = event.id
            event.response_json = json.dumps(payload)
            self.db.commit()
            return payload, False
        except IntegrityError:
            self.db.rollback()
            duplicate = self.db.scalar(
                select(UsageEvent).where(
                    UsageEvent.tenant_id == tenant_id,
                    UsageEvent.idempotency_key == idempotency_key,
                )
            )
            if duplicate:
                return json.loads(duplicate.response_json), True
            raise