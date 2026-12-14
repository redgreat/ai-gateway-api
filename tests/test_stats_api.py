"""概览统计 API：库内函数聚合口径 + 参数保护。"""

from __future__ import annotations

import uuid

import pytest

pytestmark = pytest.mark.realpg


async def insert_log(conn, status: str, total_tokens: int = 15) -> None:
    await conn.execute(
        "INSERT INTO model_call_logs (created_at, request_id, endpoint, is_stream, status, latency_ms, total_tokens)"
        " VALUES (now(), %s, '/v1/chat/completions', FALSE, %s, 100, %s)",
        (f"req-{uuid.uuid4().hex[:12]}", status, total_tokens),
    )
    await conn.commit()


def auth_headers(rsa_keys) -> dict[str, str]:
    from conftest import mint_jwt

    return {"Authorization": f"Bearer {mint_jwt(rsa_keys)}"}


class TestStatsApi:
    async def test_requires_auth(self, gateway_env) -> None:
        resp = gateway_env["client"].get("/api/v1/admin/stats/overview")
        assert resp.status_code == 401

    async def test_overview_counts_by_status(self, gateway_env, rsa_keys) -> None:
        async with gateway_env["pool"].connection() as conn:
            for status in ("SUCCESS", "SUCCESS", "UPSTREAM_ERROR", "REJECTED_LIMIT"):
                await insert_log(conn, status)
        resp = gateway_env["client"].get("/api/v1/admin/stats/overview?hours=1", headers=auth_headers(rsa_keys))
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["total"] >= 4
        assert body["success"] >= 2
        assert body["failed"] >= 1  # UPSTREAM_ERROR 计入 failed
        assert body["rejected"] >= 1  # REJECTED_ 前缀命中
        assert body["success_rate"] is not None
        assert body["total_tokens"] >= 60

    async def test_overview_zero_rate_null(self, gateway_env, rsa_keys) -> None:
        """无调用时成功率为 null 而非除零（hours=1 且新库无日志场景由空库覆盖，这里仅校验字段存在）。"""
        resp = gateway_env["client"].get("/api/v1/admin/stats/overview?hours=1", headers=auth_headers(rsa_keys))
        assert resp.status_code == 200
        assert "success_rate" in resp.json()

    async def test_trend_zero_filled_and_whitelist(self, gateway_env, rsa_keys) -> None:
        async with gateway_env["pool"].connection() as conn:
            await insert_log(conn, "SUCCESS")
        client = gateway_env["client"]
        resp = client.get("/api/v1/admin/stats/trend?hours=1&bucket_secs=300", headers=auth_headers(rsa_keys))
        assert resp.status_code == 200, resp.text
        body = resp.json()
        items = body["items"]
        assert len(items) >= 12  # 1h/5min 空桶补零
        assert sum(i["total"] for i in items) >= 1
        # 非法桶宽回退默认
        resp = client.get("/api/v1/admin/stats/trend?bucket_secs=7", headers=auth_headers(rsa_keys))
        assert resp.json()["bucket_secs"] == 300
