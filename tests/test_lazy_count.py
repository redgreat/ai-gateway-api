"""分页懒总数设计契约测试：

- 列表端点只返 rows（无 total）——大表 count 昂贵不随列表查询执行
- /count 端点带相同过滤参数单独懒查总数
- 调用日志为 offset 分页（与其他列表统一），不再是游标形态
"""

from __future__ import annotations

import uuid

import pytest

pytestmark = pytest.mark.realpg


def _headers(admin_token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {admin_token}"}


async def _insert_log(conn, **overrides) -> str:
    request_id = f"req-{uuid.uuid4().hex[:12]}"
    await conn.execute(
        "INSERT INTO model_call_logs (created_at, request_id, endpoint, is_stream, status, latency_ms,"
        " total_tokens, system_code, alias, cost_status, usage_source, total_cost)"
        " VALUES (now(), %s, '/v1/chat/completions', FALSE, 'SUCCESS', 100, 15, %s, 'gpt-e2e', 'PRICED', 'UPSTREAM', 0.001)",
        (request_id, overrides.get("system_code", "crm")),
    )
    await conn.commit()
    return request_id


class TestListHasNoTotal:
    """列表端点统一不再返 total 字段。"""

    async def test_systems_list_shape(self, gateway_env, admin_token) -> None:
        resp = gateway_env["client"].get("/api/v1/admin/systems", headers=_headers(admin_token))
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert "items" in body and "page" in body and "size" in body
        assert "total" not in body

    async def test_call_logs_list_shape_and_no_cursor(self, gateway_env, admin_token) -> None:
        resp = gateway_env["client"].get("/api/v1/admin/call-logs", headers=_headers(admin_token))
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert "items" in body
        assert "total" not in body
        assert "has_more" not in body
        assert "next_cursor" not in body


class TestCountEndpoints:
    async def test_systems_count(self, gateway_env, admin_token) -> None:
        resp = gateway_env["client"].get("/api/v1/admin/systems/count", headers=_headers(admin_token))
        assert resp.status_code == 200, resp.text
        assert isinstance(resp.json()["total"], int)

    async def test_count_not_captured_by_id_path(self, gateway_env, admin_token) -> None:
        """/count 不得被 /{id} 路径捕获——返的是 total 而不是 404/422。"""
        resp = gateway_env["client"].get("/api/v1/admin/systems/count", headers=_headers(admin_token))
        assert resp.status_code == 200
        assert "total" in resp.json()

    async def test_call_logs_count_with_filters(self, gateway_env, admin_token) -> None:
        marker = f"sys-{uuid.uuid4().hex[:8]}"
        async with gateway_env["pool"].connection() as conn:
            await _insert_log(conn, system_code=marker)
            await _insert_log(conn, system_code=marker)
            await _insert_log(conn, system_code="other")
        resp = gateway_env["client"].get(
            f"/api/v1/admin/call-logs/count?system_code={marker}", headers=_headers(admin_token)
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["total"] == 2

    async def test_call_logs_export_respects_filters(self, gateway_env, admin_token) -> None:
        marker = f"sys-{uuid.uuid4().hex[:8]}"
        async with gateway_env["pool"].connection() as conn:
            await _insert_log(conn, system_code=marker)
            await _insert_log(conn, system_code=marker)
            await _insert_log(conn, system_code="other")
        resp = gateway_env["client"].get(
            f"/api/v1/admin/call-logs/export?system_code={marker}", headers=_headers(admin_token)
        )
        assert resp.status_code == 200, resp.text
        assert "text/csv" in resp.headers.get("content-type", "")
        lines = [line for line in resp.text.strip().splitlines() if line.strip()]
        assert lines[0].startswith("created_at,")
        assert len(lines) == 3  # header + 2 rows
        assert all(marker in line for line in lines[1:])


class TestCallLogsOffsetPaging:
    async def test_offset_pagination_walks_pages(self, gateway_env, admin_token) -> None:
        marker = f"sys-{uuid.uuid4().hex[:8]}"
        ids = []
        async with gateway_env["pool"].connection() as conn:
            for _ in range(3):
                ids.append(await _insert_log(conn, system_code=marker))
        page1 = gateway_env["client"].get(
            f"/api/v1/admin/call-logs?system_code={marker}&page=1&size=2", headers=_headers(admin_token)
        )
        page2 = gateway_env["client"].get(
            f"/api/v1/admin/call-logs?system_code={marker}&page=2&size=2", headers=_headers(admin_token)
        )
        assert page1.status_code == 200 and page2.status_code == 200
        ids1 = [r["request_id"] for r in page1.json()["items"]]
        ids2 = [r["request_id"] for r in page2.json()["items"]]
        assert len(ids1) == 2
        assert len(ids2) == 1
        # 两页无交集且并集覆盖全部——offset 分页语义正确
        assert not set(ids1) & set(ids2)
        assert set(ids1) | set(ids2) == set(ids)
        # created_at 倒序：后插入的在前
        assert ids1[0] == ids[-1]
