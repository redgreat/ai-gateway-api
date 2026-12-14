"""系统设置服务测试：类型规整、密文存取、脱敏、审计。"""

from __future__ import annotations

import pytest
from lunz.core.errors import Conflict, NotFound, ValidationFailed

from app.crypto import decode_master_key
from app.repositories import settings_repo
from app.services import settings_service


# 与 conftest 相同的测试主密钥（base64 编码 32 字节）
TEST_MASTER_KEY_B64 = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8="


@pytest.fixture
def master_key() -> bytes:
    return decode_master_key(TEST_MASTER_KEY_B64)


@pytest.fixture()
async def conn(db_pool, migrated_dsn):
    async with db_pool.connection() as conn:
        yield conn


@pytest.fixture()
async def operator_id(conn):
    """种子管理员或新建 staff。"""
    cur = await conn.execute("SELECT id FROM staff ORDER BY created_at LIMIT 1")
    row = await cur.fetchone()
    if row:
        return str(row['id'])
    cur = await conn.execute(
        "INSERT INTO staff (zr_employee_no, name) VALUES ('ZR00000099', 'op') RETURNING id"
    )
    row = await cur.fetchone()
    await conn.commit()
    return str(row['id'])


class TestEncodeValue:
    def test_number(self):
        assert settings_service.encode_value("42", "number") == 42
        assert settings_service.encode_value("1.5", "number") == 1.5

    def test_boolean(self):
        assert settings_service.encode_value("true", "boolean") is True
        assert settings_service.encode_value("0", "boolean") is False

    def test_json(self):
        assert settings_service.encode_value('["a/"]', "json") == ["a/"]

    def test_invalid_number(self):
        with pytest.raises(ValidationFailed):
            settings_service.encode_value("abc", "number")

    def test_invalid_json(self):
        with pytest.raises(ValidationFailed):
            settings_service.encode_value("{broken", "json")


class TestSecretCrypto:
    def test_roundtrip(self, master_key):
        encrypted = settings_service.encrypt_if_secret("sk-live-secret", True, master_key)
        assert isinstance(encrypted, str)
        assert encrypted.startswith("enc:v1:")
        assert "sk-live-secret" not in encrypted
        assert settings_service.decrypt_if_secret(encrypted, master_key) == "sk-live-secret"

    def test_empty_not_encrypted(self, master_key):
        assert settings_service.encrypt_if_secret("", True, master_key) == ""

    def test_non_secret_passthrough(self, master_key):
        assert settings_service.encrypt_if_secret("plain", False, master_key) == "plain"

    def test_decrypt_passthrough_non_cipher(self, master_key):
        assert settings_service.decrypt_if_secret("plain", master_key) == "plain"


class TestMasking:
    def test_secret_masked_when_configured(self):
        row = {"is_secret": True, "setting_value": "enc:v1:xxxx"}
        masked = settings_service.mask_row(row)
        assert masked["setting_value"] == "__configured__"
        assert masked["configured"] is True

    def test_secret_empty_shows_unconfigured(self):
        row = {"is_secret": True, "setting_value": ""}
        masked = settings_service.mask_row(row)
        assert masked["setting_value"] == ""
        assert masked["configured"] is False

    def test_non_secret_visible(self):
        row = {"is_secret": False, "setting_value": 42}
        assert settings_service.mask_row(row)["setting_value"] == 42


class TestServiceDb:
    pytestmark = pytest.mark.asyncio

    """真实库：种子键存在、更新流转、审计落库。"""

    async def test_seed_keys_present(self, conn):
        row = await settings_repo.find_by_key(conn, "invoke.attachment_max_mb")
        assert row is not None
        assert row["setting_value"] == 20

    async def test_put_setting_updates_and_audits(self, conn, master_key, operator_id):
        updated = await settings_service.put_setting(
            conn,
            setting_key="invoke.attachment_max_mb",
            raw_value="50",
            operator_id=operator_id,
            master_key=master_key,
        )
        assert updated["setting_value"] == 50
        cur = await conn.execute(
            "SELECT action FROM admin_operation_logs WHERE action = 'setting.update' ORDER BY id DESC LIMIT 1"
        )
        row = await cur.fetchone()
        assert row is not None
        # 还原，避免影响其他测试
        await settings_service.put_setting(
            conn,
            setting_key="invoke.attachment_max_mb",
            raw_value="20",
            operator_id=operator_id,
            master_key=master_key,
        )

    async def test_put_unknown_key_404(self, conn, master_key, operator_id):
        with pytest.raises(NotFound):
            await settings_service.put_setting(
                conn,
                setting_key="nonexistent.key",
                raw_value="1",
                operator_id=operator_id,
                master_key=master_key,
            )

    async def test_create_conflict(self, conn, master_key, operator_id):
        with pytest.raises(Conflict):
            await settings_service.create_setting(
                conn,
                setting_key="invoke.attachment_max_mb",
                raw_value="1",
                value_type="number",
                setting_name="重复",
                is_secret=False,
                remark=None,
                operator_id=operator_id,
                master_key=master_key,
            )
