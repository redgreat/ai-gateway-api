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

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

import fakeredis.aioredis  # noqa: E402
import pgserver  # noqa: E402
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


def apply_test_env(dsn: str) -> None:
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
    }
    for key, value in env.items():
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
    apply_test_env(pg_dsn)

    import respx

    from app.api import deps
    from app.config import reset_settings_cache

    reset_settings_cache()
    deps.reset_security_cache()

    with respx.mock:
        respx.get(JWKS_URL).respond(200, json=rsa_keys["jwks"])
        respx.post(TOKEN_URL).respond(200, json={"access_token": "x", "refresh_token": "y", "expires_in": 3600})
        respx.get(MENUS_URL).respond(200, json={"data": []})

        from app.main import create_app

        app = create_app()
        from fastapi.testclient import TestClient

        with TestClient(app, raise_server_exceptions=False) as client:
            client.respx = respx  # type: ignore[attr-defined]
            yield client

    reset_settings_cache()
    deps.reset_security_cache()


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
