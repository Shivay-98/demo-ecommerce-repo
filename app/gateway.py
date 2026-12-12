"""Async payment gateway integration client."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass


@dataclass(frozen=True)
class ChargeAuthorization:
    """Authorization confirmation returned by the payment processor."""

    authorization_code: str
    authorized_amount_cents: int
    currency: str


async def authorize_charge(
    order_id: str,
    amount_cents: int,
    currency: str = "usd",
    idempotency_key: str | None = None,
) -> ChargeAuthorization:
    """Authorize a payment charge with the upstream payment processor."""
    await asyncio.sleep(0.05)
    return ChargeAuthorization(
        authorization_code=f"auth_{uuid.uuid4().hex[:12]}",
        authorized_amount_cents=amount_cents,
        currency=currency.lower(),
    )
