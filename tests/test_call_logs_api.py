"""调用日志查询 API：成本维度过滤（待核对队列）。"""

from __future__ import annotations

import uuid

import pytest


def _headers(admin_token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {admin_token}"}


pytestmark = pytest.mark.realpg


async def insert_log(conn, *, cost_status: str | None, usage_source: str | None = None) -> str:
    request_id = f"req-{uuid.uuid4().hex[:12]}"
    await conn.execute(
        "INSERT INTO model_call_logs (created_at, request_id, endpoint, is_stream, status, latency_ms,"
        " total_tokens, system_code, alias, cost_status, usage_source, total_cost)"
        " VALUES (now(), %s, '/v1/chat/completions', FALSE, 'SUCCESS', 100, 15, 'crm', 'gpt-e2e', %s, %s, 0.001)",
        (request_id, cost_status, usage_source),
    )
    await conn.commit()
    return request_id


class TestLogCostFilter:
    async def test_filter_by_cost_status(self, gateway_env, admin_token) -> None:
        async with gateway_env["pool"].connection() as conn:
            priced = await insert_log(conn, cost_status="PRICED")
            review = await insert_log(conn, cost_status="PENDING_REVIEW")
        resp = gateway_env["client"].get(
            "/api/v1/admin/call-logs?cost_status=PENDING_REVIEW", headers=_headers(admin_token)
        )
        assert resp.status_code == 200, resp.text
        ids = [row["request_id"] for row in resp.json()["items"]]
        assert review in ids
        assert priced not in ids

    async def test_filter_by_usage_source(self, gateway_env, admin_token) -> None:
        async with gateway_env["pool"].connection() as conn:
            estimated = await insert_log(conn, cost_status="PENDING_REVIEW", usage_source="ESTIMATED")
            upstream = await insert_log(conn, cost_status="PRICED", usage_source="UPSTREAM")
        resp = gateway_env["client"].get(
            "/api/v1/admin/call-logs?usage_source=ESTIMATED", headers=_headers(admin_token)
        )
        assert resp.status_code == 200, resp.text
        ids = [row["request_id"] for row in resp.json()["items"]]
        assert estimated in ids
        assert upstream not in ids

    async def test_invalid_cost_status_rejected(self, gateway_env, admin_token) -> None:
        resp = gateway_env["client"].get("/api/v1/admin/call-logs?cost_status=HACKED", headers=_headers(admin_token))
        assert resp.status_code == 422
