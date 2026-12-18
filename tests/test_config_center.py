"""配置中心接入网关的集成测试：init_settings 两阶段装载与进程级替换。

链路：mock Apollo 服务端 → init_settings() → get_settings() 读到 overlay 值。
不依赖真实 Apollo/Nacos——客户端契约测试在 lunz-config 包里。
"""

from __future__ import annotations

import httpx
import pytest

from app.config import Settings, get_settings, init_settings, reset_settings_cache


@pytest.fixture(autouse=True)
def clean_settings_cache():
    reset_settings_cache()
    yield
    reset_settings_cache()


def apollo_handler(request: httpx.Request) -> httpx.Response:
    if "/configfiles/json/ai-gateway/default/application" in request.url.path:
        # 覆盖 redis 键前缀 + 日志级别——选无破坏性字段验证
        return httpx.Response(200, json={"redis.key_prefix": "center:", "logging.level": "DEBUG"})
    return httpx.Response(404)


@pytest.mark.asyncio
async def test_init_settings_without_center_is_static(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AIGW_CONFIG", "nonexistent-test-config.yml")  # 隔离真实 conf/config.yml
    settings = await init_settings()
    assert settings.config_center.enabled is False
    assert get_settings() is settings  # 进程级实例已替换


@pytest.mark.asyncio
async def test_init_settings_with_apollo_overlay(monkeypatch: pytest.MonkeyPatch) -> None:
    """启用配置中心：overlay 生效且 env 仍优先。"""
    monkeypatch.setenv("AIGW_CONFIG", "nonexistent-test-config.yml")  # 隔离真实 conf/config.yml

    # 把 mock transport 注入 ApolloClient 的默认构造——monkeypatch httpx.AsyncClient
    real_client = httpx.AsyncClient

    def patched_client(*args, **kwargs):  # type: ignore[no-untyped-def]
        kwargs["transport"] = httpx.MockTransport(apollo_handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", patched_client)

    overlay_cfg = {
        "enabled": True,
        "provider": "apollo",
        "apollo": {"server_url": "http://apollo.test", "app_id": "ai-gateway", "namespaces": ["application"]},
    }
    settings = await Settings.load_remote(config_center=overlay_cfg)
    assert settings.redis.key_prefix == "center:"
    assert settings.logging.level == "DEBUG"
    # 未覆盖的键保持默认
    assert settings.api.port == 8080


@pytest.mark.asyncio
async def test_env_beats_center(monkeypatch: pytest.MonkeyPatch) -> None:
    real_client = httpx.AsyncClient

    def patched_client(*args, **kwargs):  # type: ignore[no-untyped-def]
        kwargs["transport"] = httpx.MockTransport(apollo_handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", patched_client)
    monkeypatch.setenv("AIGW_REDIS__KEY_PREFIX", "env:")
    monkeypatch.setenv("AIGW_CONFIG", "nonexistent-test-config.yml")  # 隔离真实 conf/config.yml

    overlay_cfg = {
        "enabled": True,
        "provider": "apollo",
        "apollo": {"server_url": "http://apollo.test", "app_id": "ai-gateway"},
    }
    settings = await Settings.load_remote(config_center=overlay_cfg)
    assert settings.redis.key_prefix == "env:"  # env 打赢配置中心
    assert settings.logging.level == "DEBUG"  # 未被 env 覆盖的仍走中心


def test_sls_disabled_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AIGW_CONFIG", "nonexistent-test-config.yml")
    settings = Settings.load()
    assert settings.logging.sls.enabled is False
    assert settings.logging.sls_options(settings.service_name) is None
    assert settings.logging.levels == {}


def test_sls_enabled_requires_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AIGW_CONFIG", "nonexistent-test-config.yml")
    settings = Settings.load(
        security={"api_key_pepper": "pepper", "channel_secret_key": "key"},
        logging={"sls": {"enabled": True}},
    )
    problems = settings.validate_runtime_requirements(role="worker")
    assert any("logging.sls.endpoint" in problem for problem in problems)
    assert any("logging.sls.access_key_secret" in problem for problem in problems)


def test_sls_options_carries_config(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AIGW_CONFIG", "nonexistent-test-config.yml")
    settings = Settings.load(
        security={"api_key_pepper": "pepper", "channel_secret_key": "key"},
        logging={
            "level": "DEBUG",
            "levels": {"httpx": "WARNING"},
            "sls": {
                "enabled": True,
                "endpoint": "cn-hangzhou.log.aliyuncs.com",
                "project": "p",
                "logstore": "l",
                "access_key_id": "ak",
                "access_key_secret": "sk",
            },
        },
    )
    options = settings.logging.sls_options(settings.service_name)
    assert options is not None
    assert options.topic == settings.service_name
    assert options.endpoint == "cn-hangzhou.log.aliyuncs.com"
    assert settings.logging.levels == {"httpx": "WARNING"}
    assert settings.validate_runtime_requirements(role="worker") == []


@pytest.mark.asyncio
async def test_center_unreachable_hard_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    """required=True（默认）：配置中心不可达必须启动失败。"""
    from lunz.config import RemoteConfigError

    monkeypatch.setenv("AIGW_CONFIG", "nonexistent-test-config.yml")  # 隔离真实 conf/config.yml
    overlay_cfg = {
        "enabled": True,
        "provider": "apollo",
        "apollo": {"server_url": "http://127.0.0.1:1", "app_id": "ai-gateway"},
    }
    with pytest.raises(RemoteConfigError):
        await Settings.load_remote(config_center=overlay_cfg)


@pytest.mark.asyncio
async def test_center_unreachable_optional_degrades(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AIGW_CONFIG", "nonexistent-test-config.yml")  # 隔离真实 conf/config.yml
    overlay_cfg = {
        "enabled": True,
        "provider": "apollo",
        "required": False,
        "apollo": {"server_url": "http://127.0.0.1:1", "app_id": "ai-gateway"},
    }
    settings = await Settings.load_remote(config_center=overlay_cfg)
    assert settings.api.port == 8080  # 降级为本地配置启动成功
