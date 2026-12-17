"""系统设置服务：密文存取 is_secret 配置、读取脱敏、OSS 配置装配。"""

from __future__ import annotations

import base64
from typing import Any

from lunz.core.errors import Conflict, NotFound, ValidationFailed
from lunz.db.pool import DictConnection

from app.crypto import decrypt_secret, encrypt_secret
from app.repositories import admin_logs_repo, settings_repo
from app.repositories.admin_logs_repo import sanitize_snapshot

_SECRET_CIPHER_PREFIX = "enc:v1:"  # noqa: S105 - 密文格式前缀，非密码


def encode_value(raw: str, value_type: str) -> Any:
    """把表单字符串值按类型规整为 JSONB 值。"""
    if value_type == "number":
        try:
            return int(raw) if "." not in raw else float(raw)
        except ValueError as exc:
            raise ValidationFailed(fields={"setting_value": "必须是数字"}) from exc
    if value_type == "boolean":
        return raw.strip().lower() in ("true", "1", "yes")
    if value_type == "json":
        import json

        try:
            return json.loads(raw)
        except ValueError as exc:
            raise ValidationFailed(fields={"setting_value": "必须是合法 JSON"}) from exc
    return raw


def encrypt_if_secret(value: Any, is_secret: bool, master_key: bytes) -> Any:
    """is_secret 值加密为 enc:v1:<base64> 字符串存 JSONB；空串不加密（未配置态）。"""
    if not is_secret or not isinstance(value, str) or not value:
        return value
    blob = encrypt_secret(value, master_key)
    return _SECRET_CIPHER_PREFIX + base64.b64encode(blob).decode()


def decrypt_if_secret(value: Any, master_key: bytes) -> Any:
    if isinstance(value, str) and value.startswith(_SECRET_CIPHER_PREFIX):
        blob = base64.b64decode(value[len(_SECRET_CIPHER_PREFIX) :])
        return decrypt_secret(blob, master_key)
    return value


def mask_row(row: dict[str, Any]) -> dict[str, Any]:
    """读接口脱敏：is_secret 非空值只回显是否已配置。"""
    if row.get("is_secret"):
        value = row.get("setting_value")
        configured = bool(isinstance(value, str) and value)
        row = {**row, "setting_value": "__configured__" if configured else "", "configured": configured}
    return row


async def list_settings(
    conn: DictConnection, *, offset: int = 0, limit: int = 200, keyword: str = ""
) -> list[dict[str, Any]]:
    rows = await settings_repo.list_settings(conn, offset=offset, limit=limit, keyword=keyword)
    return [mask_row(row) for row in rows]


async def count_settings(conn: DictConnection, *, keyword: str = "") -> int:
    return await settings_repo.count_settings(conn, keyword=keyword)


async def put_setting(
    conn: DictConnection,
    *,
    setting_key: str,
    raw_value: str,
    operator_id: str,
    master_key: bytes,
    request_id: str = "",
) -> dict[str, Any]:
    """按现有定义更新值；key 不存在则 404。is_secret 审计快照已脱敏。"""
    row = await settings_repo.find_by_key(conn, setting_key)
    if row is None:
        raise NotFound(f"设置 {setting_key} 不存在")
    typed = encode_value(raw_value, row["value_type"])
    stored = encrypt_if_secret(typed, bool(row["is_secret"]), master_key)
    async with conn.transaction():
        updated = await settings_repo.update_value(conn, setting_key, stored, operator_id, row["version"])
        if updated is None:
            raise Conflict("并发冲突，请刷新后重试")
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "setting.update",
                "resource_type": "setting",
                "resource_id": row["id"],
                "before_data": sanitize_snapshot(mask_row(row)),
                "after_data": sanitize_snapshot(mask_row(updated)),
                "request_id": request_id,
            },
        )
    return mask_row(updated)


async def create_setting(
    conn: DictConnection,
    *,
    setting_key: str,
    raw_value: str,
    value_type: str,
    setting_name: str,
    is_secret: bool,
    remark: str | None,
    operator_id: str,
    master_key: bytes,
    request_id: str = "",
) -> dict[str, Any]:
    if await settings_repo.find_by_key(conn, setting_key) is not None:
        raise Conflict(f"设置 {setting_key} 已存在")
    typed = encode_value(raw_value, value_type)
    stored = encrypt_if_secret(typed, is_secret, master_key)
    async with conn.transaction():
        row = await settings_repo.upsert_setting(
            conn,
            setting_key=setting_key,
            setting_value=stored,
            value_type=value_type,
            setting_name=setting_name,
            is_secret=is_secret,
            remark=remark,
            operator_id=operator_id,
        )
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "setting.create",
                "resource_type": "setting",
                "resource_id": row["id"],
                "after_data": sanitize_snapshot(mask_row(row)),
                "request_id": request_id,
            },
        )
    return mask_row(row)
