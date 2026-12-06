from app.db import SessionLocal, engine
from app.models import Base, Plan, Subscription, Tenant


def seed():
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        plans = [
            Plan(id="free", name="Free", monthly_api_calls_limit=1000,
                 monthly_tokens_limit=100_000, api_call_cost_micros=100,
                 input_token_cost_micros_per_1m=1_000_000,
                 cached_input_token_cost_micros_per_1m=250_000,
                 output_token_cost_micros_per_1m=3_000_000),
            Plan(id="pro", name="Pro", monthly_api_calls_limit=50_000,
                 monthly_tokens_limit=5_000_000, api_call_cost_micros=50,
                 input_token_cost_micros_per_1m=800_000,
                 cached_input_token_cost_micros_per_1m=200_000,
                 output_token_cost_micros_per_1m=2_400_000),
        ]
        for plan in plans:
            if not db.get(Plan, plan.id):
                db.add(plan)

        tenants = [
            ("tenant_free_demo", "Demo Free Tenant", "sub_free_demo", "free"),
            ("tenant_pro_demo", "Demo Pro Tenant", "sub_pro_demo", "pro"),
        ]
        for tenant_id, name, subscription_id, plan_id in tenants:
            if not db.get(Tenant, tenant_id):
                db.add(Tenant(id=tenant_id, name=name))
            if not db.get(Subscription, subscription_id):
                db.add(Subscription(
                    id=subscription_id, tenant_id=tenant_id,
                    plan_id=plan_id, status="active",
                ))
        db.commit()
        print("Seeded plans and demo tenants successfully.")
    finally:
        db.close()


if __name__ == "__main__":
    seed()
