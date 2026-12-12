"""Pydantic request and response schemas for checkout endpoints."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class CheckoutRequest(BaseModel):
    """Incoming payment checkout payload."""

    order_id: str = Field(..., min_length=1, max_length=128)
    idempotency_key: str = Field(..., min_length=1, max_length=128)
    amount_cents: int = Field(..., gt=0)
    currency: str = Field(default="usd", min_length=3, max_length=16)


class CheckoutResponse(BaseModel):
    """Result of processing a checkout request."""

    status: str
    payment_id: str
    idempotency_key: str
    amount_cents: int


class PaymentRecord(BaseModel):
    """Serialized persisted payment record."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    order_id: str
    idempotency_key: str
    amount_cents: int
    currency: str
    status: str
    created_at: datetime
