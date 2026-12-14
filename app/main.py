"""FastAPI application entrypoint for the demo e-commerce checkout service."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Query , HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import gateway
from app.db import engine, get_db, init_db
from app.models import Payment, Product
from app.schemas import CheckoutRequest, CheckoutResponse, PaymentRecord
from pydantic import BaseModel

@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Initialize schema on startup and dispose database engine on shutdown."""
    await init_db()
    try:
        yield
    finally:
        await engine.dispose()


app = FastAPI(
    title="Demo E-Commerce Checkout Service",
    version="0.1.0",
    lifespan=lifespan,
)

# trigger FlowMesh verification
@app.get("/health")
async def health_check() -> dict[str, str]:
    """Liveness health check endpoint."""
    return {"status": "ok"}


@app.get("/payments", response_model=list[PaymentRecord])
async def list_payments(
    idempotency_key: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
) -> list[Payment]:
    """Return persisted payment records, optionally filtered by idempotency key."""
    stmt = select(Payment).order_by(Payment.created_at.asc())
    if idempotency_key is not None:
        stmt = stmt.where(Payment.idempotency_key == idempotency_key)
    result = await db.scalars(stmt)
    return list(result.all())


@app.post("/checkout", response_model=CheckoutResponse)
async def create_checkout(
    payload: CheckoutRequest,
    db: AsyncSession = Depends(get_db),
) -> CheckoutResponse:
    """Process an order checkout request and record the authorized charge."""
    existing = await db.scalar(
        select(Payment).where(Payment.idempotency_key == payload.idempotency_key)
    )
    if existing is not None:
        return CheckoutResponse(
            status="idempotent",
            payment_id=existing.id,
            idempotency_key=existing.idempotency_key,
            amount_cents=existing.amount_cents,
        )

    await gateway.authorize_charge(
        order_id=payload.order_id,
        amount_cents=payload.amount_cents,
        currency=payload.currency,
        idempotency_key=payload.idempotency_key,
    )

    payment = Payment(
        order_id=payload.order_id,
        idempotency_key=payload.idempotency_key,
        amount_cents=payload.amount_cents,
        currency=payload.currency.lower(),
        status="charged",
    )
    db.add(payment)
    await db.commit()
    await db.refresh(payment)

    return CheckoutResponse(
        status="charged",
        payment_id=payment.id,
        idempotency_key=payment.idempotency_key,
        amount_cents=payment.amount_cents,
    )


class ReserveRequest(BaseModel):
    sku: str
    quantity: int


@app.post("/inventory/reserve")
async def reserve_inventory(
    payload: ReserveRequest,
    db: AsyncSession = Depends(get_db),
):
    product = await db.scalar(select(Product).where(Product.sku == payload.sku))
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")

    # Bug 1: No validation against negative/zero quantity
    # Bug 2: Non-atomic read-modify-write allows concurrent requests to oversell stock
    if product.stock < payload.quantity:
        raise HTTPException(status_code=409, detail="Insufficient stock")

    product.stock -= payload.quantity
    await db.commit()
    await db.refresh(product)

    return {
        "sku": product.sku,
        "reserved": payload.quantity,
        "remaining_stock": product.stock,
    }


    
class RedeemCouponRequest(BaseModel):
    code: str
    order_id: str


@app.post("/coupons/redeem")
async def redeem_coupon(
    payload: RedeemCouponRequest,
    db: AsyncSession = Depends(get_db),
):
    coupon = await db.scalar(select(Coupon).where(Coupon.code == payload.code))
    if coupon is None:
        raise HTTPException(status_code=404, detail="Coupon not found")

    # Bug: Non-atomic check-then-increment across an async yield lets concurrent
    # requests redeem a single-use coupon multiple times (used_count > max_uses).
    if coupon.used_count >= coupon.max_uses:
        raise HTTPException(status_code=409, detail="Coupon usage limit reached")

    # Simulate async fraud / eligibility check before committing
    await asyncio.sleep(0.05)

    coupon.used_count += 1
    await db.commit()
    await db.refresh(coupon)

    return {
        "code": coupon.code,
        "order_id": payload.order_id,
        "discount_cents": coupon.discount_cents,
        "used_count": coupon.used_count,
        "max_uses": coupon.max_uses,
    }
# trigger flowmesh pr check
# trigger flowmesh pr check2

# trigger fresh flowmesh run

# trigger flowmesh re-run
