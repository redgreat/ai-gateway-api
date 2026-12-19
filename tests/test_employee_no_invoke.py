"""工号格式校验开关的端到端测试：设置热生效 + 调用面拒绝。

pytestmark=realpg：需要真实 PG（pgserver）+ 快照 NOTIFY 重载。
"""

from __future__ import annotations

import asyncio

import pytest
import respx
from conftest import CHAT_PAYLOAD, CHAT_RESPONSE, UPSTREAM_BASE, invoke_headers
from httpx import Response

from app.services import settings_service

pytestmark = pytest.mark.realpg

_SETTING_KEY = "gateway.user_employee_no_format_required"


async def _set_switch(pool, operator: str, enabled: bool) -> None:
    async with pool.connection() as conn:
        await settings_service.put_setting(
            conn,
            setting_key=_SETTING_KEY,
            raw_value="true" if enabled else "false",
            operator_id=operator,
            master_key=b"k" * 32,
        )
        await conn.commit()


async def _wait_switch(store, expected: bool) -> None:
    for _ in range(100):  # 最多 10s，等快照 NOTIFY 重载
        if store.user_employee_no_required is expected:
            return
        await asyncio.sleep(0.1)
    raise TimeoutError(f"快照未在 10s 内热生效开关（期望 {expected}）")


class TestEmployeeNoInvoke:
    async def test_switch_gates_employee_no_format(self, gateway_env) -> None:
        client = gateway_env["client"]
        store = client.app.state.aigw.snapshot

        # 默认关闭：非工号格式 user 放行（上游 mock 返回 200）
        await _set_switch(gateway_env["pool"], gateway_env["operator"], False)
        await _wait_switch(store, False)
        with respx.mock:
            respx.post(f"{UPSTREAM_BASE}/v1/chat/completions").mock(return_value=Response(200, json=CHAT_RESPONSE))
            resp = client.post(
                "/v1/chat/completions",
                json=CHAT_PAYLOAD,
                headers=invoke_headers(gateway_env["key"]["plaintext"], **{"X-GW-User": "zhangsan@example.com"}),
            )
            assert resp.status_code == 200, resp.text

        # 改设置开启 → 快照秒级热生效 → 非法工号被拒
        await _set_switch(gateway_env["pool"], gateway_env["operator"], True)
        await _wait_switch(store, True)
        resp = client.post(
            "/v1/chat/completions",
            json=CHAT_PAYLOAD,
            headers=invoke_headers(gateway_env["key"]["plaintext"], **{"X-GW-User": "zhangsan@example.com"}),
        )
        assert resp.status_code == 400, resp.text
        assert resp.json()["error"]["code"] == "SOURCE_FIELD_REQUIRED"

        # 开启时合法工号（大写 ZR，提取层转小写）放行
        with respx.mock:
            respx.post(f"{UPSTREAM_BASE}/v1/chat/completions").mock(return_value=Response(200, json=CHAT_RESPONSE))
            resp = client.post(
                "/v1/chat/completions",
                json=CHAT_PAYLOAD,
                headers=invoke_headers(gateway_env["key"]["plaintext"], **{"X-GW-User": "ZR12345678"}),
            )
            assert resp.status_code == 200, resp.text

        # 恢复关闭，避免影响其他测试
        await _set_switch(gateway_env["pool"], gateway_env["operator"], False)
        await _wait_switch(store, False)
