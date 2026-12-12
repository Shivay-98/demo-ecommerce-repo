"""Standalone concurrent reproducer verifying duplicate rows under simultaneous checkout."""

from __future__ import annotations

import asyncio
import os
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import httpx

REPO_ROOT = Path(__file__).resolve().parents[1]


def _reserve_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


async def _wait_for_health(base_url: str, timeout_seconds: float = 10.0) -> None:
    deadline = time.monotonic() + timeout_seconds
    async with httpx.AsyncClient(base_url=base_url, timeout=2.0) as client:
        while time.monotonic() < deadline:
            try:
                resp = await client.get("/health")
                if resp.status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.1)
    raise TimeoutError(f"Server at {base_url} failed health check within {timeout_seconds}s")


async def test_concurrent_checkout_persists_duplicate_rows(tmp_path: Path) -> None:
    port = _reserve_free_port()
    db_path = tmp_path / "concurrency_repro.db"
    log_path = tmp_path / "uvicorn.log"
    base_url = f"http://127.0.0.1:{port}"

    env = os.environ.copy()
    env["DEMO_DB_URL"] = f"sqlite+aiosqlite:///{db_path.as_posix()}"

    with log_path.open("w", encoding="utf-8") as log_file:
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ],
            cwd=str(REPO_ROOT),
            env=env,
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )
        try:
            await _wait_for_health(base_url)

            payload = {
                "order_id": "ord-concurrent-1",
                "idempotency_key": "idem-concurrent-key-1",
                "amount_cents": 5000,
                "currency": "usd",
            }
            barrier = asyncio.Barrier(2)

            async with httpx.AsyncClient(base_url=base_url, timeout=10.0) as client:
                async def fire_checkout() -> httpx.Response:
                    await barrier.wait()
                    return await client.post("/checkout", json=payload)

                resp_a, resp_b = await asyncio.gather(fire_checkout(), fire_checkout())

                assert resp_a.status_code == 200
                assert resp_b.status_code == 200

                body_a = resp_a.json()
                body_b = resp_b.json()
                assert body_a["status"] == "charged"
                assert body_b["status"] == "charged"
                assert body_a["payment_id"] != body_b["payment_id"]

                payments_resp = await client.get(
                    "/payments",
                    params={"idempotency_key": "idem-concurrent-key-1"},
                )
                assert payments_resp.status_code == 200
                persisted = payments_resp.json()
                assert len(persisted) == 2

            with sqlite3.connect(db_path) as conn:
                row_count = conn.execute(
                    "SELECT COUNT(*) FROM payments WHERE idempotency_key = ?",
                    ("idem-concurrent-key-1",),
                ).fetchone()[0]
                assert row_count == 2
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
