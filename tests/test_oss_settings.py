"""OSS 配置校验：provider=direct/sts 的必填字段分支。"""

from __future__ import annotations

import os

import pytest

from app.config import Settings


@pytest.fixture()
def isolated_config_env(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """屏蔽本地 conf/config.yml 与 AIGW_OSS__* 环境变量，保证测试密闭。"""
    monkeypatch.setenv("AIGW_CONFIG", str(tmp_path / "absent.yml"))
    for var in list(os.environ):
        if var.startswith("AIGW_OSS"):
            monkeypatch.delenv(var, raising=False)


@pytest.mark.usefixtures("isolated_config_env")
class TestOssConfigValidation:
    @staticmethod
    def _settings_with_oss(**oss_kwargs: object) -> Settings:
        settings = Settings()
        settings.oss.enabled = True
        for key, value in oss_kwargs.items():
            setattr(settings.oss, key, value)
        return settings

    def test_direct_requires_ak_fields(self) -> None:
        problems = self._settings_with_oss(provider="direct").validate_runtime_requirements(role="worker")
        oss_problems = [p for p in problems if p.startswith("oss.")]
        assert any("endpoint" in p for p in oss_problems)
        assert any("access_key_id" in p for p in oss_problems)

    def test_direct_complete_passes(self) -> None:
        problems = self._settings_with_oss(
            provider="direct",
            endpoint="https://oss-cn-hangzhou.aliyuncs.com",
            bucket="b",
            access_key_id="ak",
            access_key_secret="sk",
        ).validate_runtime_requirements(role="worker")
        assert not [p for p in problems if p.startswith("oss.")]

    def test_sts_requires_internal_fields(self) -> None:
        problems = self._settings_with_oss(provider="sts").validate_runtime_requirements(role="worker")
        oss_problems = [p for p in problems if p.startswith("oss.")]
        assert any("identity_url" in p for p in oss_problems)
        assert any("app_code" in p for p in oss_problems)
        assert any("sts_url" in p for p in oss_problems)
        # direct 字段不应出现在 sts 必填清单里
        assert not any("access_key" in p for p in oss_problems)

    def test_sts_complete_passes(self) -> None:
        problems = self._settings_with_oss(
            provider="sts",
            identity_url="https://id.example/token",
            client_id="cid",
            client_secret="sec",
            scope="sre-service-api",
            sts_url="https://sre.example/api/v1/buckets/sts",
            app_code="app-1",
            bucket="b",
        ).validate_runtime_requirements(role="worker")
        assert not [p for p in problems if p.startswith("oss.")]

    def test_disabled_skips_validation(self) -> None:
        settings = Settings()
        problems = settings.validate_runtime_requirements(role="worker")
        assert not [p for p in problems if p.startswith("oss.")]
