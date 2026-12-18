"""集成测试设施：真实 PG（pgserver）+ fakeredis + 自签 RS256 JWKS。

- 会话级 pgserver 实例 + 每测试独立数据库；
- fakeredis 替换 redis.asyncio.from_url（Lua 由 lupa 支持）；
- JWKS 用 respx 拦截，UCS 登录 / 菜单端点同为 mock；
- 测试客户端走 TestClient（触发完整 lifespan：迁移、快照、sink）。
"""

from __future__ import annotations

import asyncio
import base64
import os
import sys
import tempfile
import time
import uuid
from typing import Any

import pytest

from app.crypto import decode_master_key
from app.services import channels_service, keys_service, models_service, pricing_service, systems_service

ALL_DAY_PERIODS = [{"day_type": "ALL", "start_min": 0, "end_min": 1440, "input_price": 10.0, "output_price": 30.0}]


async def make_published_price_policy(conn, operator: str, name: str = "默认计价", periods: list | None = None) -> dict:
    """创建并发布价格策略，返回策略行（含 current_version_id）。"""
    policy = await pricing_service.create_policy(
        conn, values={"name": name, "periods": periods or ALL_DAY_PERIODS}, operator_id=operator
    )
    return await pricing_service.publish_policy(conn, str(policy["id"]), version=0, operator_id=operator)


if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

import fakeredis.aioredis  # noqa: E402
import pixeltable_pgserver as pgserver  # noqa: E402
import psycopg  # noqa: E402
import redis.asyncio as aioredis  # noqa: E402
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402

# ---- 会话级 PG ----


@pytest.fixture(scope="session")
def pg_server():
    srv = pgserver.get_server(tempfile.mkdtemp(prefix="aigw-pg"))
    yield srv


async def _create_database(base_uri: str, name: str) -> str:
    conn = await psycopg.AsyncConnection.connect(base_uri, autocommit=True)
    try:
        await conn.execute(f'CREATE DATABASE "{name}"')
    finally:
        await conn.close()
    return base_uri.rsplit("/", 1)[0] + f"/{name}"


@pytest.fixture()
async def pg_dsn(pg_server) -> str:
    name = "t" + uuid.uuid4().hex[:12]
    return await _create_database(pg_server.get_uri(), name)


# ---- RSA 密钥对 + JWKS ----


def _b64url_uint(value: int) -> str:
    raw = value.to_bytes((value.bit_length() + 7) // 8, "big")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


@pytest.fixture(scope="session")
def rsa_keys() -> dict[str, Any]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = key.public_key().public_numbers()
    private_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    jwks = {
        "keys": [
            {
                "kty": "RSA",
                "kid": "test-key-1",
                "use": "sig",
                "alg": "RS256",
                "n": _b64url_uint(public.n),
                "e": _b64url_uint(public.e),
            }
        ]
    }
    return {"private_pem": private_pem, "jwks": jwks, "kid": "test-key-1"}


def mint_jwt(
    rsa_keys: dict[str, Any],
    *,
    username: str = "ZR00000001",
    staff_no: str = "ZR00000001",
    roles: list[str] | None = None,
    widgets: list[str] | None = None,
    exp_in: int = 3600,
) -> str:
    import jwt as pyjwt

    now = int(time.time())
    claims = {
        "sub": username,
        "user_name": username,
        "staff_no": staff_no,
        "name": "测试用户",
        "exp": now + exp_in,
        "iat": now,
        "iss": "ucs-test",
    }
    if roles is not None:
        claims["roles"] = roles
    if widgets is not None:
        claims["widgets"] = widgets
    return pyjwt.encode(claims, rsa_keys["private_pem"], algorithm="RS256", headers={"kid": rsa_keys["kid"]})


ALL_WIDGETS = [
    "dashboard:view",
    "channel:view",
    "channel:edit",
    "model:view",
    "model:edit",
    "model:publish",
    "system:view",
    "system:edit",
    "apikey:view",
    "apikey:edit",
    "routing:view",
    "routing:edit",
    "routing:kill",
    "staff:view",
    "staff:edit",
    "log:view",
    "price:view",
    "price:edit",
    "setting:view",
    "setting:edit",
    "alert-sender:view",
    "alert-sender:edit",
    "alert-log:view",
    "alert-rule:view",
    "alert-rule:edit",
]


@pytest.fixture()
def admin_token(rsa_keys) -> str:
    return mint_jwt(rsa_keys, widgets=ALL_WIDGETS)


# ---- 环境变量与应用 ----

TEST_MASTER_KEY = base64.b64encode(b"k" * 32).decode()
TEST_PEPPER = "test-pepper-0123456789"
JWKS_URL = "https://ucs.test.local/jwks"
TOKEN_URL = "https://ucs.test.local/oauth/token"  # noqa: S105 - 测试端点非密码
MENUS_URL = "https://ucs.test.local/api/menus"
USERS_URL = "https://ucs.test.local/api/v1/user/users"


def apply_test_env(dsn: str, monkeypatch: pytest.MonkeyPatch | None = None) -> None:
    """注入测试环境变量。传 monkeypatch 时用它注册（测试结束自动还原，防跨测试泄漏）；否则直写 os.environ。"""
    env = {
        "AIGW_DATABASE__DSN": dsn,
        "AIGW_SECURITY__API_KEY_PEPPER": TEST_PEPPER,
        "AIGW_SECURITY__CHANNEL_SECRET_KEY": TEST_MASTER_KEY,
        "AIGW_UCS__TOKEN_URL": TOKEN_URL,
        "AIGW_UCS__JWKS_URL": JWKS_URL,
        "AIGW_UCS__MENUS_URL": MENUS_URL,
        "AIGW_UCS__ISSUER": "ucs-test",
        "AIGW_UCS__CLIENT_ID": "test-client",
        "AIGW_UCS__CLIENT_SECRET": "test-secret",
        "AIGW_REDIS__URL": "redis://localhost:6379/0",
        "AIGW_RUNTIME__SNAPSHOT_POLL_SECONDS": "3600",
        "AIGW_LOGGING__LEVEL": "WARNING",
        # OSS 显式钉死：本地 conf/config.yml 的 oss 段不应影响测试
        "AIGW_OSS__ENABLED": "false",
        "AIGW_OSS__KEY_PREFIX": "",
    }
    for key, value in env.items():
        if monkeypatch is not None:
            monkeypatch.setenv(key, value)
        else:
            os.environ[key] = value


@pytest.fixture()
def fake_redis(monkeypatch):
    server = fakeredis.FakeServer()

    def factory(*args: Any, **kwargs: Any) -> Any:
        return fakeredis.aioredis.FakeRedis(server=server, decode_responses=True)

    monkeypatch.setattr(aioredis, "from_url", factory)
    yield server


@pytest.fixture()
async def app_client(pg_dsn, fake_redis, rsa_keys, monkeypatch):
    """完整应用：真迁移 + 真快照 + fakeredis。UCS/JWKS 用 respx mock。"""
    apply_test_env(pg_dsn, monkeypatch)

    import respx

    from app.config import reset_settings_cache

    reset_settings_cache()

    with respx.mock:
        respx.get(JWKS_URL).respond(200, json=rsa_keys["jwks"])
        respx.post(TOKEN_URL).respond(200, json={"access_token": "x", "refresh_token": "y", "expires_in": 3600})
        respx.get(MENUS_URL).respond(200, json={"data": []})
        # 用户详情（部门同步）：默认返回固定部门，具体用例可另建路由覆盖
        respx.get(url__startswith=f"{USERS_URL}/").respond(200, json={"data": {"departmentName": "研发中心"}})

        from app.main import create_app

        app = create_app()
        from fastapi.testclient import TestClient

        with TestClient(app, raise_server_exceptions=False) as client:
            client.respx = respx  # type: ignore[attr-defined]
            yield client

    reset_settings_cache()


@pytest.fixture()
async def db_pool(pg_dsn):
    from lunz.db.pool import create_pool

    pool = create_pool(pg_dsn, min_size=1, max_size=4)
    yield pool
    await pool.close()


@pytest.fixture()
async def migrated_dsn(pg_dsn):
    """只跑迁移，不起应用。返回 dsn。"""
    from lunz.db.migrate import upgrade_on_startup

    await upgrade_on_startup(pg_dsn, script_location="db/migrations")
    return pg_dsn


MASTER_KEY = decode_master_key(base64.b64encode(b"k" * 32).decode())

# ---- 调用面共享设施（test_invoke_flow / test_invoke_attachments 共用） ----

UPSTREAM_BASE = "https://upstream.test.local"

CHAT_RESPONSE = {
    "id": "chatcmpl-1",
    "object": "chat.completion",
    "created": 1,
    "model": "gpt-real-1",
    "choices": [{"index": 0, "message": {"role": "assistant", "content": "你好"}, "finish_reason": "stop"}],
    "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
}


@pytest.fixture()
async def gateway_env(app_client, pg_dsn):
    """在已启动应用旁建数据：渠道 + 模型 + 别名发布 + 系统 + Key。返回关键句柄。"""
    from lunz.db.pool import create_pool

    pool = create_pool(pg_dsn, min_size=1, max_size=4)
    async with pool.connection() as conn:
        cur = await conn.execute("INSERT INTO staff (zr_employee_no, name) VALUES ('ZR00000001', 'op') RETURNING id")
        operator = (await cur.fetchone())["id"]
        await conn.commit()

        channel = await channels_service.create_channel(
            conn,
            values={
                "name": "ch-e2e",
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
        policy = await make_published_price_policy(conn, operator)
        alias = await models_service.create_alias(
            conn, values={"alias": "gpt-e2e", "modality": "CHAT", "price_policy_id": policy["id"]}, operator_id=operator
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
            values={"name": "crm-key", "key_type": "MODEL", "owner_type": "SYSTEM"},
            pepper="test-pepper-0123456789",
            key_prefix="sk-gw",
            operator_id=operator,
        )
        await conn.commit()

    # 等快照 NOTIFY 重载：轮询直到 Key 在快照可见（确定性，避免全量负载下固定 sleep 不够的偶发失败）
    from app.crypto import hash_api_key

    digest = hash_api_key(key["plaintext"], TEST_PEPPER)
    store = app_client.app.state.aigw.snapshot
    for _ in range(100):  # 最多 10s
        if store.key_by_hash(digest) is not None:
            break
        await asyncio.sleep(0.1)
    else:
        raise TimeoutError("快照 10s 内未装载新种子数据")
    yield {
        "client": app_client,
        "dsn": pg_dsn,
        "pool": pool,
        "operator": operator,
        "channel": channel,
        "model": model,
        "alias": alias,
        "system": system,
        "key": key,
        "price_policy": policy,
    }
    await pool.close()


async def wait_sink(client, minimum: int = 1, timeout: float = 4.0) -> None:  # noqa: ASYNC109
    """确定性等待 sink 写入，代替固定 sleep。"""
    state = client.app.state.aigw
    deadline = time.time() + timeout
    while time.time() < deadline:
        if state.sink.written >= minimum:
            return
        await asyncio.sleep(0.1)
    raise AssertionError(
        f"sink 未在 {timeout}s 内写入（written={state.sink.written}, errors={state.sink.write_errors}）"
    )


def invoke_headers(key_plaintext: str, **extra: str) -> dict[str, str]:
    headers = {
        "Authorization": f"Bearer {key_plaintext}",
        "X-GW-System": "crm",
        "X-GW-Module": "visit",
        "X-GW-User": "zr00000099",
        "X-GW-Trace-Id": "trace-e2e-1",
        "X-GW-Sdk-Version": "0.1.0",
    }
    headers.update(extra)
    return headers


CHAT_PAYLOAD = {
    "model": "gpt-e2e",
    "messages": [{"role": "user", "content": "hi"}],
}
