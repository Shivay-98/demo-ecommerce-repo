"""Sequential functional and validation tests for the checkout API."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from httpx import ASGITransport
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db import create_db_engine, get_db, init_db
from app.main import app


@pytest.fixture
async def client(tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    """Provide an AsyncClient wired to an isolated per-test SQLite WAL database."""
    db_file = tmp_path / "test_checkout.db"
    test_engine = create_db_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}")
    await init_db(test_engine)

    session_factory = async_sessionmaker(
        test_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    async def override_get_db() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    transport = ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
            yield ac
    finally:
        app.dependency_overrides.clear()
        await test_engine.dispose()


async def test_health_check(client: httpx.AsyncClient) -> None:
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_sqlite_wal_pragmas_configured(tmp_path: Path) -> None:
    db_file = tmp_path / "pragmas.db"
    test_engine = create_db_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}")
    try:
        async with test_engine.connect() as conn:
            journal_mode = (await conn.execute(text("PRAGMA journal_mode"))).scalar_one()
            synchronous = (await conn.execute(text("PRAGMA synchronous"))).scalar_one()
            busy_timeout = (await conn.execute(text("PRAGMA busy_timeout"))).scalar_one()
        assert str(journal_mode).lower() == "wal"
        assert int(synchronous) == 1
        assert int(busy_timeout) == 5000
    finally:
        await test_engine.dispose()


async def test_checkout_creates_new_charge(client: httpx.AsyncClient) -> None:
    payload = {
        "order_id": "ord-1001",
        "idempotency_key": "idem-1001",
        "amount_cents": 2499,
        "currency": "USD",
    }
    response = await client.post("/checkout", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "charged"
    assert body["idempotency_key"] == "idem-1001"
    assert body["amount_cents"] == 2499
    assert body["payment_id"]

    payments_resp = await client.get("/payments", params={"idempotency_key": "idem-1001"})
    assert payments_resp.status_code == 200
    rows = payments_resp.json()
    assert len(rows) == 1
    assert rows[0]["id"] == body["payment_id"]
    assert rows[0]["order_id"] == "ord-1001"
    assert rows[0]["amount_cents"] == 2499
    assert rows[0]["currency"] == "usd"
    assert rows[0]["status"] == "charged"


async def test_sequential_duplicate_idempotency_key_returns_idempotent(
    client: httpx.AsyncClient,
) -> None:
    payload = {
        "order_id": "ord-2001",
        "idempotency_key": "idem-dup-01",
        "amount_cents": 4990,
        "currency": "usd",
    }
    first = await client.post("/checkout", json=payload)
    assert first.status_code == 200
    first_body = first.json()
    assert first_body["status"] == "charged"

    second = await client.post("/checkout", json=payload)
    assert second.status_code == 200
    second_body = second.json()
    assert second_body["status"] == "idempotent"
    assert second_body["payment_id"] == first_body["payment_id"]
    assert second_body["idempotency_key"] == "idem-dup-01"
    assert second_body["amount_cents"] == 4990

    payments_resp = await client.get("/payments", params={"idempotency_key": "idem-dup-01"})
    assert payments_resp.status_code == 200
    rows = payments_resp.json()
    assert len(rows) == 1
    assert rows[0]["id"] == first_body["payment_id"]


async def test_different_idempotency_keys_create_distinct_charges(
    client: httpx.AsyncClient,
) -> None:
    first_resp = await client.post(
        "/checkout",
        json={
            "order_id": "ord-3001",
            "idempotency_key": "idem-key-a",
            "amount_cents": 1500,
        },
    )
    second_resp = await client.post(
        "/checkout",
        json={
            "order_id": "ord-3002",
            "idempotency_key": "idem-key-b",
            "amount_cents": 3200,
        },
    )
    assert first_resp.status_code == 200
    assert second_resp.status_code == 200

    first_body = first_resp.json()
    second_body = second_resp.json()
    assert first_body["status"] == "charged"
    assert second_body["status"] == "charged"
    assert first_body["payment_id"] != second_body["payment_id"]

    all_payments = await client.get("/payments")
    assert all_payments.status_code == 200
    assert len(all_payments.json()) == 2

    filtered = await client.get("/payments", params={"idempotency_key": "idem-key-b"})
    assert filtered.status_code == 200
    assert len(filtered.json()) == 1
    assert filtered.json()[0]["order_id"] == "ord-3002"


@pytest.mark.parametrize(
    "bad_payload",
    [
        {"order_id": "ord-bad-0", "idempotency_key": "idem-bad-0", "amount_cents": 0},
        {"order_id": "ord-bad-neg", "idempotency_key": "idem-bad-neg", "amount_cents": -500},
        {"order_id": "", "idempotency_key": "idem-bad-ord", "amount_cents": 1000},
        {"order_id": "ord-bad-key", "idempotency_key": "", "amount_cents": 1000},
    ],
)
async def test_invalid_checkout_payload_rejected(
    client: httpx.AsyncClient,
    bad_payload: dict[str, object],
) -> None:
    response = await client.post("/checkout", json=bad_payload)
    assert response.status_code == 422

    payments_resp = await client.get("/payments")
    assert payments_resp.status_code == 200
    assert payments_resp.json() == []
