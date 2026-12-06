from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import declarative_base, relationship

Base = declarative_base()


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Tenant(Base):
    __tablename__ = "tenants"

    id = Column(String, primary_key=True)
    name = Column(String, nullable=False)
    stripe_customer_id = Column(String, nullable=True, unique=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)

    subscriptions = relationship("Subscription", back_populates="tenant")
    usage_events = relationship("UsageEvent", back_populates="tenant")


class Plan(Base):
    __tablename__ = "plans"

    id = Column(String, primary_key=True)
    name = Column(String, nullable=False)
    monthly_api_calls_limit = Column(Integer, nullable=False)
    monthly_tokens_limit = Column(Integer, nullable=False)
    api_call_cost_micros = Column(Integer, nullable=False)
    input_token_cost_micros_per_1m = Column(Integer, nullable=False)
    cached_input_token_cost_micros_per_1m = Column(Integer, nullable=False)
    output_token_cost_micros_per_1m = Column(Integer, nullable=False)


class Subscription(Base):
    __tablename__ = "subscriptions"

    id = Column(String, primary_key=True)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    plan_id = Column(String, ForeignKey("plans.id"), nullable=False)
    status = Column(String, nullable=False, default="active")
    stripe_subscription_id = Column(String, nullable=True, unique=True)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)

    tenant = relationship("Tenant", back_populates="subscriptions")
    plan = relationship("Plan")


class UsageEvent(Base):
    __tablename__ = "usage_events"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_tenant_idempotency"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    idempotency_key = Column(String, nullable=False)
    usage_type = Column(String, nullable=False)
    quantity = Column(Integer, nullable=False)
    cost_micros = Column(Integer, nullable=False)
    breakdown_json = Column(Text, nullable=False)
    response_json = Column(Text, nullable=False)
    created_at = Column(DateTime, default=utc_now, nullable=False, index=True)

    tenant = relationship("Tenant", back_populates="usage_events")


class ProcessedWebhookEvent(Base):
    __tablename__ = "processed_webhook_events"

    stripe_event_id = Column(String, primary_key=True)
    event_type = Column(String, nullable=False)
    processed_at = Column(DateTime, default=utc_now, nullable=False)


class UsageAlert(Base):
    __tablename__ = "usage_alerts"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "usage_type",
            "billing_month",
            "threshold",
            name="uq_usage_alert",
        ),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    usage_type = Column(String, nullable=False)
    billing_month = Column(String, nullable=False)
    threshold = Column(String, nullable=False)
    used = Column(Integer, nullable=False)
    limit = Column(Integer, nullable=False)
    created_at = Column(DateTime, default=utc_now, nullable=False)