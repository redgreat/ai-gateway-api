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


def auth_headers(rsa_keys, widgets: list[str] | None = None) -> dict[str, str]:
    from conftest import ALL_WIDGETS, mint_jwt

    return {"Authorization": f"Bearer {mint_jwt(rsa_keys, widgets=widgets if widgets is not None else ALL_WIDGETS)}"}


class TestStatsApi:
    async def test_requires_auth(self, gateway_env) -> None:
        resp = gateway_env["client"].get("/api/v1/admin/stats/overview")
        assert resp.status_code == 401

    async def test_overview_requires_only_login(self, gateway_env, rsa_keys) -> None:
        """概览是登录落地页：无 dashboard:view 控件也应可读取（合并 3bfba54 回归）。"""
        for path in ("overview", "trend", "cost"):
            resp = gateway_env["client"].get(
                f"/api/v1/admin/stats/{path}?hours=1",
                headers=auth_headers(rsa_keys, widgets=[]),
            )
            assert resp.status_code == 200, f"{path}: {resp.text}"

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


async def insert_cost_log(
    conn,
    *,
    system_code: str = "crm",
    alias: str = "gpt-e2e",
    user_login: str = "zhangsan",
    total_cost: float = 0.001,
    cost_status: str = "PRICED",
) -> None:
    import uuid as _uuid

    await conn.execute(
        "INSERT INTO model_call_logs (created_at, request_id, endpoint, is_stream, status, latency_ms, total_tokens,"
        " system_code, alias, user_login, input_cost, output_cost, total_cost, cost_status)"
        " VALUES (now(), %s, '/v1/chat/completions', FALSE, 'SUCCESS', 100, 15, %s, %s, %s, %s, %s, %s, %s)",
        (
            f"req-{_uuid.uuid4().hex[:12]}",
            system_code,
            alias,
            user_login,
            total_cost / 3,
            total_cost * 2 / 3,
            total_cost,
            cost_status,
        ),
    )
    await conn.commit()


class TestCostStats:
    async def test_overview_includes_cost(self, gateway_env, rsa_keys) -> None:
        async with gateway_env["pool"].connection() as conn:
            await insert_cost_log(conn, total_cost=0.006)
            await insert_cost_log(conn, total_cost=0.004, cost_status="PENDING_REVIEW")
        resp = gateway_env["client"].get("/api/v1/admin/stats/overview?hours=1", headers=auth_headers(rsa_keys))
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["total_cost"] >= 0.009, "概览应含成本合计"
        assert body["cost_pending_review"] >= 1, "待核对笔数应统计"

    async def test_cost_by_system_dim(self, gateway_env, rsa_keys) -> None:
        async with gateway_env["pool"].connection() as conn:
            await insert_cost_log(conn, system_code="crm", total_cost=0.01)
            await insert_cost_log(conn, system_code="crm", total_cost=0.02)
            await insert_cost_log(conn, system_code="oa", total_cost=0.005)
        resp = gateway_env["client"].get("/api/v1/admin/stats/cost?hours=1&dim=system", headers=auth_headers(rsa_keys))
        assert resp.status_code == 200, resp.text
        items = resp.json()["items"]
        crm = next((i for i in items if i["dim_value"] == "crm"), None)
        oa = next((i for i in items if i["dim_value"] == "oa"), None)
        assert crm is not None and abs(crm["total_cost"] - 0.03) < 1e-8
        assert crm["calls"] >= 2
        assert oa is not None
        # 成本降序：crm 应排在 oa 前
        values = [i["dim_value"] for i in items if i["dim_value"] in ("crm", "oa")]
        assert values.index("crm") < values.index("oa")

    async def test_cost_dim_whitelist(self, gateway_env, rsa_keys) -> None:
        resp = gateway_env["client"].get("/api/v1/admin/stats/cost?dim=evil", headers=auth_headers(rsa_keys))
        assert resp.status_code == 422, "非法维度应被 pattern 拦截"

    async def test_cost_pending_review_counted(self, gateway_env, rsa_keys) -> None:
        async with gateway_env["pool"].connection() as conn:
            await insert_cost_log(conn, cost_status="PENDING_REVIEW")
        resp = gateway_env["client"].get("/api/v1/admin/stats/cost?hours=1&dim=alias", headers=auth_headers(rsa_keys))
        items = resp.json()["items"]
        row = next((i for i in items if i["dim_value"] == "gpt-e2e"), None)
        assert row is not None and row["pending_review"] >= 1
