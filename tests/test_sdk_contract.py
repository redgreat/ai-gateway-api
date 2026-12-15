"""SDK ↔ 网关契约测试：真实 ai-gateway-sdk 客户端打真实网关应用。

为什么不用 TestClient：TestClient 的 lifespan 跑在 portal 线程的事件循环里，
而 httpx2.ASGITransport 会把请求跑在 pytest-asyncio 的循环里——跨循环使用
asyncio 队列/连接池会炸。因此本文件在同一事件循环内手动驱动 lifespan。

契约点：官方 SDK 写法可用、来源头正确到达并落日志、错误体映射为 typed 异常。
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import time
from collections.abc import AsyncIterator

import pytest
import respx
from httpx import Response

from app.crypto import decode_master_key
from app.services import channels_service, keys_service, models_service, systems_service

pytestmark = pytest.mark.realpg

MASTER_KEY = decode_master_key(base64.b64encode(b"k" * 32).decode())
UPSTREAM_BASE = "https://upstream.test.local"

CHAT_RESPONSE = {
    "id": "chatcmpl-1",
    "object": "chat.completion",
    "created": 1,
    "model": "gpt-real-1",
    "choices": [{"index": 0, "message": {"role": "assistant", "content": "你好，契约"}, "finish_reason": "stop"}],
    "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
}


class LifespanContext:
    """最小 lifespan 驱动器：在当前事件循环跑 startup/shutdown。"""

    def __init__(self, app) -> None:  # noqa: ANN401
        self.app = app

    async def __aenter__(self):  # noqa: ANN202
        scope = {"type": "lifespan", "asgi": {"version": "3.0"}}
        self._in: asyncio.Queue = asyncio.Queue()
        self._out: asyncio.Queue = asyncio.Queue()
        self._task = asyncio.create_task(self.app(scope, self._in.get, self._out.put))
        await self._in.put({"type": "lifespan.startup"})
        while True:
            msg = await asyncio.wait_for(self._out.get(), timeout=30)
            if msg["type"] == "lifespan.startup.complete":
                return self
            if msg["type"] == "lifespan.startup.failed":
                raise RuntimeError(f"lifespan 启动失败：{msg}")

    async def __aexit__(self, *exc: object) -> None:
        await self._in.put({"type": "lifespan.shutdown"})
        with contextlib.suppress(Exception):
            while True:
                msg = await asyncio.wait_for(self._out.get(), timeout=10)
                if msg["type"] in ("lifespan.shutdown.complete", "lifespan.shutdown.failed"):
                    break
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await self._task


@pytest.fixture()
async def contract_env(pg_dsn, fake_redis, monkeypatch) -> AsyncIterator[dict]:
    """同循环起真实应用 + 播种数据 + SDK 客户端。"""

    # tests 非 package 不能 import conftest——环境注入在此复制一份（与 conftest.apply_test_env 同源）
    env = {
        "AIGW_DATABASE__DSN": pg_dsn,
        "AIGW_SECURITY__API_KEY_PEPPER": "test-pepper-0123456789",
        "AIGW_SECURITY__CHANNEL_SECRET_KEY": base64.b64encode(b"k" * 32).decode(),
        "AIGW_UCS__TOKEN_URL": "https://ucs.test.local/oauth/token",
        "AIGW_UCS__JWKS_URL": "https://ucs.test.local/jwks",
        "AIGW_UCS__MENUS_URL": "https://ucs.test.local/api/menus",
        "AIGW_UCS__ISSUER": "ucs-test",
        "AIGW_UCS__CLIENT_ID": "test-client",
        "AIGW_UCS__CLIENT_SECRET": "test-secret",
        "AIGW_REDIS__URL": "redis://localhost:6379/0",
        "AIGW_RUNTIME__SNAPSHOT_POLL_SECONDS": "3600",
        "AIGW_LOGGING__LEVEL": "WARNING",
    }
    for key, value in env.items():
        monkeypatch.setenv(key, value)

    from app.api import deps
    from app.config import reset_settings_cache

    reset_settings_cache()
    deps.reset_security_cache()

    from app.main import create_app

    app = create_app()
    async with LifespanContext(app):
        # 播种：渠道 + 模型 + 别名 + 系统 + Key
        state = app.state.aigw
        async with state.pool.connection() as conn:
            cur = await conn.execute(
                "INSERT INTO staff (zr_employee_no, name) VALUES ('ZR00000001', 'op') RETURNING id"
            )
            operator = (await cur.fetchone())["id"]
            await conn.commit()

            channel = await channels_service.create_channel(
                conn,
                values={
                    "name": "ch-contract",
                    "protocol": "OPENAI_COMPATIBLE",
                    "base_url": UPSTREAM_BASE,
                    "secret": "sk-upstream-secret",
                },
                master_key=MASTER_KEY,
                operator_id=operator,
            )
            await conn.execute("UPDATE channels SET last_test_ok = TRUE WHERE id = %s", (channel["id"],))
            await channels_service.activate_channel(conn, str(channel["id"]), operator_id=operator)
            model = await channels_service.add_channel_model(
                conn,
                str(channel["id"]),
                values={"upstream_model": "gpt-real-1", "modality": "CHAT", "capabilities": {"stream": True}},
                operator_id=operator,
            )
            from conftest import make_published_price_policy

            from app.services import routing_service  # noqa: F401 - 保证模块装配一致

            policy = await make_published_price_policy(conn, operator)
            alias = await models_service.create_alias(
                conn,
                values={"alias": "gpt-contract", "modality": "CHAT", "price_policy_id": str(policy["id"])},
                operator_id=operator,
            )
            await models_service.add_route(
                conn, str(alias["id"]), values={"channel_model_id": model["id"]}, operator_id=operator
            )
            await models_service.publish_alias(conn, str(alias["id"]), operator_id=operator)
            system = await systems_service.create_system(
                conn, values={"system_code": "crm", "name": "CRM", "access_mode": "SDK_PYTHON"}, operator_id=operator
            )
            key = await keys_service.create_key(
                conn,
                values={
                    "name": "crm-key",
                    "key_type": "MODEL",
                    "owner_type": "SYSTEM",
                    "bound_system_id": system["id"],
                },
                pepper="test-pepper-0123456789",
                key_prefix="sk-gw",
                operator_id=operator,
            )
            await conn.commit()

        await asyncio.sleep(1.0)  # 快照 NOTIFY 重载（去抖 200ms + 余量）

        import httpx2
        from ai_gateway import AsyncAIGateway

        transport = httpx2.ASGITransport(app=app)
        sdk = AsyncAIGateway(
            base_url="http://contract.test/v1",
            api_key=key["plaintext"],
            system="crm",
            module="visit",
            user="zr00000099",
            max_retries=0,
            http_client=httpx2.AsyncClient(transport=transport),
        )
        yield {"app": app, "state": state, "sdk": sdk, "key": key, "dsn": pg_dsn}
        await sdk.close()

    from app.config import reset_settings_cache as reset2

    reset2()
    deps.reset_security_cache()


async def wait_sink(state, minimum: int = 1, timeout: float = 4.0) -> None:  # noqa: ASYNC109
    deadline = time.time() + timeout
    while time.time() < deadline:
        if state.sink.written >= minimum:
            return
        await asyncio.sleep(0.1)
    raise AssertionError(f"sink 未写入（written={state.sink.written} errors={state.sink.write_errors}）")


MESSAGES = [{"role": "user", "content": "hi"}]


class TestSdkContract:
    async def test_chat_completion_official_style(self, contract_env) -> None:
        """官方 SDK 写法打通：响应解析、usage、来源头落日志。"""
        sdk = contract_env["sdk"]
        with respx.mock:
            route = respx.post(f"{UPSTREAM_BASE}/v1/chat/completions").mock(
                return_value=Response(200, json=CHAT_RESPONSE)
            )
            resp = await sdk.chat.completions.create(model="gpt-contract", messages=MESSAGES)

        assert resp.choices[0].message.content == "你好，契约"
        assert resp.usage.total_tokens == 15
        assert route.called
        # 上游收到改写后的模型名 + 渠道密钥
        sent = route.calls[0].request
        assert sent.headers["authorization"] == "Bearer sk-upstream-secret"

        await wait_sink(contract_env["state"])
        async with contract_env["state"].pool.connection() as conn:
            cur = await conn.execute(
                "SELECT system_code, module, user_login, trace_id, sdk_version, status "
                "FROM model_call_logs ORDER BY id DESC LIMIT 1"
            )
            row = await cur.fetchone()
        assert row["system_code"] == "crm"
        assert row["module"] == "visit"
        assert row["user_login"] == "zr00000099"
        assert row["trace_id"]  # SDK 自动生成的 trace 落库了
        assert "ai-gateway-sdk-python" in (row["sdk_version"] or "")

    async def test_scope_override_lands_in_log(self, contract_env) -> None:
        """scope() 覆盖的使用人正确落库。"""
        from ai_gateway import scope

        sdk = contract_env["sdk"]
        with respx.mock:
            respx.post(f"{UPSTREAM_BASE}/v1/chat/completions").mock(return_value=Response(200, json=CHAT_RESPONSE))
            with scope(user="zr00000077", trace_id="biz-contract-1"):
                await sdk.chat.completions.create(model="gpt-contract", messages=MESSAGES)

        await wait_sink(contract_env["state"])
        async with contract_env["state"].pool.connection() as conn:
            cur = await conn.execute(
                "SELECT user_login, trace_id FROM model_call_logs WHERE trace_id = 'biz-contract-1'"
            )
            row = await cur.fetchone()
        assert row is not None
        assert row["user_login"] == "zr00000077"

    async def test_model_not_published_typed_error(self, contract_env) -> None:
        """未发布别名 → typed ModelNotPublished，code/request_id 齐。"""
        import openai
        from ai_gateway import ModelNotPublished

        sdk = contract_env["sdk"]
        with pytest.raises(ModelNotPublished) as exc_info:
            await sdk.chat.completions.create(model="no-such-alias", messages=MESSAGES)
        exc = exc_info.value
        assert exc.code == "MODEL_NOT_PUBLISHED"
        assert exc.status_code == 404
        assert exc.request_id  # 网关 X-Request-Id 透传
        assert isinstance(exc, openai.APIStatusError)

    async def test_invalid_key_typed_error(self, contract_env) -> None:
        """错 Key → typed InvalidApiKey（不区分原因防探测）。"""
        import httpx2
        from ai_gateway import AsyncAIGateway, InvalidApiKey

        transport = httpx2.ASGITransport(app=contract_env["app"])
        bad = AsyncAIGateway(
            base_url="http://contract.test/v1",
            api_key="sk-gw-wrong-key-aaaaaaaaaaaaaaaa",
            system="crm",
            module="visit",
            user="u1",
            max_retries=0,
            http_client=httpx2.AsyncClient(transport=transport),
        )
        with pytest.raises(InvalidApiKey) as exc_info:
            await bad.chat.completions.create(model="gpt-contract", messages=MESSAGES)
        assert exc_info.value.status_code == 401
        await bad.close()

    async def test_streaming_through_sdk(self, contract_env) -> None:
        """SSE 流式经 SDK 逐 chunk 解析。"""
        sdk = contract_env["sdk"]
        sse_lines = [
            'data: {"id":"c1","object":"chat.completion.chunk","created":1,"model":"gpt-real-1",'
            '"choices":[{"index":0,"delta":{"role":"assistant","content":"合"},"finish_reason":null}]}',
            'data: {"id":"c1","object":"chat.completion.chunk","created":1,"model":"gpt-real-1",'
            '"choices":[{"index":0,"delta":{"content":"同"},"finish_reason":null}]}',
            'data: {"id":"c1","object":"chat.completion.chunk","created":1,"model":"gpt-real-1",'
            '"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}',
            "data: [DONE]",
            "",
        ]

        def sse_response() -> Response:
            return Response(
                200,
                content="\n\n".join(sse_lines).encode(),
                headers={"content-type": "text/event-stream"},
            )

        with respx.mock:
            respx.post(f"{UPSTREAM_BASE}/v1/chat/completions").mock(side_effect=lambda req: sse_response())
            stream = await sdk.chat.completions.create(model="gpt-contract", messages=MESSAGES, stream=True)
            text = ""
            async for chunk in stream:
                if chunk.choices and chunk.choices[0].delta.content:
                    text += chunk.choices[0].delta.content
        assert text == "合同"
