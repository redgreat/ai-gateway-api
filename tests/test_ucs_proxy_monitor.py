"""UCS 代理与系统监控端点测试。"""

from __future__ import annotations

import pytest
import respx
from httpx import Response

pytestmark = pytest.mark.realpg


def _headers(admin_token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {admin_token}"}


class TestUcsProxy:
    async def test_get_forwards_token_and_passthrough(self, gateway_env, admin_token) -> None:
        seen = {}

        def callback(request):
            seen["authorization"] = request.headers.get("authorization")
            return Response(200, json={"data": [{"id": "r1", "name": "网关管理员"}]})

        with respx.mock:
            respx.get("https://ucs.test.local/api/v1/user/roles/applications/app-1").mock(side_effect=callback)
            resp = gateway_env["client"].get(
                "/api/v1/admin/ucs/v1/user/roles/applications/app-1", headers=_headers(admin_token)
            )
        assert resp.status_code == 200, resp.text
        assert resp.json()["data"][0]["name"] == "网关管理员"
        assert seen["authorization"] == f"Bearer {admin_token}"

    async def test_post_paging_forwards_body_and_query(self, gateway_env, admin_token) -> None:
        seen = {}

        def callback(request):
            seen["body"] = request.content.decode()
            seen["query"] = request.url.query.decode()
            return Response(200, json={"records": []})

        with respx.mock:
            respx.post("https://ucs.test.local/api/v1/user/roles/users/extension/paging").mock(side_effect=callback)
            resp = gateway_env["client"].post(
                "/api/v1/admin/ucs/v1/user/roles/users/extension/paging?x=1",
                headers=_headers(admin_token),
                json={"filter": {"op": "and", "rules": []}, "pageIndex": 1, "pageSize": 10},
            )
        assert resp.status_code == 200, resp.text
        assert "pageIndex" in seen["body"]
        assert seen["query"] == "x=1"

    async def test_path_outside_whitelist_rejected(self, gateway_env, admin_token) -> None:
        resp = gateway_env["client"].get("/api/v1/admin/ucs/v1/admin/secrets", headers=_headers(admin_token))
        assert resp.status_code == 422

    async def test_path_traversal_rejected(self, gateway_env, admin_token) -> None:
        resp = gateway_env["client"].get(
            "/api/v1/admin/ucs/v1/user/roles%2f..%2f..%2fetc", headers=_headers(admin_token)
        )
        assert resp.status_code in (404, 422)

    async def test_upstream_error_passthrough(self, gateway_env, admin_token) -> None:
        with respx.mock:
            respx.get("https://ucs.test.local/api/v1/user/roles/applications/app-1").mock(
                return_value=Response(403, json={"errorMessage": ["无权访问"]})
            )
            resp = gateway_env["client"].get(
                "/api/v1/admin/ucs/v1/user/roles/applications/app-1", headers=_headers(admin_token)
            )
        assert resp.status_code == 403
        assert "无权访问" in resp.text

    async def test_unauthenticated_rejected(self, gateway_env) -> None:
        resp = gateway_env["client"].get("/api/v1/admin/ucs/v1/user/roles/applications/app-1")
        assert resp.status_code == 401

    async def test_ucs_meta_exposes_application_id(self, gateway_env, admin_token) -> None:
        resp = gateway_env["client"].get("/api/v1/admin/ucs-meta", headers=_headers(admin_token))
        assert resp.status_code == 200, resp.text
        # 测试配置 MENUS_URL=https://ucs.test.local/api/menus，末尾段即 menus
        assert resp.json()["application_id"] == "menus"


class TestMonitor:
    async def test_system_snapshot_shape(self, gateway_env, admin_token) -> None:
        resp = gateway_env["client"].get("/api/v1/admin/monitor/system", headers=_headers(admin_token))
        assert resp.status_code == 200, resp.text
        body = resp.json()
        process = body["process"]
        assert process["pid"] > 0
        assert process["rss_bytes"] > 0
        assert process["threads"] >= 1
        assert process["uptime_seconds"] >= 0
        host = body["host"]
        assert host["cpu_count_logical"] >= 1
        assert host["mem_total_bytes"] > 0
        deps = body["dependencies"]
        assert deps["postgres"]["ok"] is True
        assert deps["postgres"]["latency_ms"] >= 0
        assert deps["redis"]["ok"] is True
        snap = body["snapshot"]
        assert "loaded" in snap
        assert "aliases" in snap
        assert snap["active_versions"] == {snap["config_version"]: 1}

    async def test_unauthenticated_rejected(self, gateway_env) -> None:
        resp = gateway_env["client"].get("/api/v1/admin/monitor/system")
        assert resp.status_code == 401
