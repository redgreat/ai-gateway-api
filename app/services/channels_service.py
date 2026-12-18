"""渠道服务：CRUD + 测连 + 状态流转 + 审计同事务。"""

from __future__ import annotations

import time
from typing import Any

import httpx
from lunz.core.errors import BadRequest, Conflict, NotFound
from lunz.db import jsonb
from psycopg import AsyncConnection

from app.crypto import decrypt_secret, encrypt_secret, secret_fingerprint
from app.domain.enums import ChannelAdminStatus
from app.domain.statemachines import channel_deletable, check_channel_transition
from app.domain.text import join_names
from app.errors import ChannelNotVerified
from app.gateway.executor import upstream_url
from app.repositories import admin_logs_repo, channels_repo
from app.repositories.admin_logs_repo import sanitize_snapshot

SECRET_CHANGE_MARKER = "***changed***"  # noqa: S105 - 脱敏标记非密码


async def create_channel(
    conn: AsyncConnection,
    *,
    values: dict[str, Any],
    master_key: bytes,
    operator_id: str,
    request_id: str = "",
    client_ip: str | None = None,
) -> dict[str, Any]:
    plaintext = str(values.pop("secret"))
    if not plaintext.strip():
        raise BadRequest("渠道密钥不能为空")
    values["secret_ciphertext"] = encrypt_secret(plaintext, master_key)
    values["secret_key_version"] = 1
    values["secret_fingerprint"] = secret_fingerprint(plaintext)
    values["created_by_id"] = operator_id
    if values.get("timeout_config"):
        values["timeout_config"] = dict(values["timeout_config"])
    if values.get("extra_headers"):
        values["extra_headers"] = dict(values["extra_headers"])
    async with conn.transaction():
        row = await channels_repo.insert_channel(conn, values)
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "channel.create",
                "resource_type": "channel",
                "resource_id": row["id"],
                "after_data": sanitize_snapshot({**row, "secret_ciphertext": SECRET_CHANGE_MARKER}),
                "request_id": request_id,
                "client_ip": client_ip,
            },
        )
    return row


async def list_channels(
    conn: AsyncConnection, *, page: int, size: int, keyword: str = "", admin_status: str = ""
) -> list[dict[str, Any]]:
    return await channels_repo.list_channels(
        conn, offset=(page - 1) * size, limit=size, keyword=keyword, admin_status=admin_status
    )


async def count_channels(conn: AsyncConnection, *, keyword: str = "", admin_status: str = "") -> int:
    return await channels_repo.count_channels(conn, keyword=keyword, admin_status=admin_status)


async def get_channel(conn: AsyncConnection, channel_id: str) -> dict[str, Any]:
    row = await channels_repo.find_channel(conn, channel_id)
    if row is None:
        raise NotFound(f"渠道 {channel_id} 不存在")
    return row


async def update_channel(
    conn: AsyncConnection,
    channel_id: str,
    *,
    version: int,
    changes: dict[str, Any],
    master_key: bytes,
    operator_id: str,
    request_id: str = "",
    client_ip: str | None = None,
) -> dict[str, Any]:
    before = await get_channel(conn, channel_id)
    if before["admin_status"] == ChannelAdminStatus.ACTIVE and "base_url" in changes:
        pass  # 启用中允许改地址？—— 允许，但需重新测连才能保持 ACTIVE 的规则置后；一期先允许
    updates: dict[str, Any] = {}
    for key in ("name", "base_url", "billing_mode", "timeout_config", "extra_headers", "remark"):
        if key in changes:
            value = changes[key]
            updates[key] = (
                jsonb(dict(value)) if key in ("timeout_config", "extra_headers") and value is not None else value
            )
    secret_changed = False
    if changes.get("secret"):
        plaintext = str(changes["secret"])
        updates["secret_ciphertext"] = encrypt_secret(plaintext, master_key)
        updates["secret_key_version"] = int(before.get("secret_key_version") or 1)
        updates["secret_fingerprint"] = secret_fingerprint(plaintext)
        secret_changed = True
    async with conn.transaction():
        row = await channels_repo.update_channel(conn, channel_id, version, updates, operator_id)
        if row is None:
            raise Conflict("版本冲突，请刷新后重试")
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "channel.update",
                "resource_type": "channel",
                "resource_id": channel_id,
                "before_data": sanitize_snapshot(before),
                "after_data": sanitize_snapshot({**row, "secret_changed": secret_changed}),
                "request_id": request_id,
                "client_ip": client_ip,
            },
        )
    return row


async def test_channel(
    conn: AsyncConnection,
    channel_id: str,
    *,
    master_key: bytes,
    http_client: httpx.AsyncClient,
    operator_id: str,
    timeout_ms: int = 10000,
) -> dict[str, Any]:
    """测连：取模型清单（GET /v1/models）。结果落库；仅成功才可激活。"""
    row = await channels_repo.find_channel(conn, channel_id, with_secret=True)
    if row is None:
        raise NotFound(f"渠道 {channel_id} 不存在")
    try:
        plaintext = decrypt_secret(
            bytes(row["secret_ciphertext"]), master_key, key_version=int(row["secret_key_version"])
        )
    except Exception as exc:  # noqa: BLE001
        await channels_repo.record_test_result(conn, channel_id, ok=False, error="密钥解密失败（主密钥不符）")
        raise BadRequest("渠道密钥解密失败，请重新录入密钥") from exc

    url = upstream_url(str(row["base_url"]), "/v1/models")
    started = time.perf_counter()
    ok = False
    error_message = ""
    latency_ms = 0
    try:
        response = await http_client.get(
            url,
            headers={"Authorization": f"Bearer {plaintext}"},
            timeout=timeout_ms / 1000,
        )
        latency_ms = int((time.perf_counter() - started) * 1000)
        ok = response.status_code == 200
        if not ok:
            error_message = f"HTTP {response.status_code}"
    except Exception as exc:  # noqa: BLE001
        latency_ms = int((time.perf_counter() - started) * 1000)
        error_message = type(exc).__name__
    await channels_repo.record_test_result(conn, channel_id, ok=ok, error=error_message or None)
    return {"ok": ok, "latency_ms": latency_ms, "error": error_message or None, "tested_at": time.time()}


async def activate_channel(
    conn: AsyncConnection,
    channel_id: str,
    *,
    operator_id: str,
    request_id: str = "",
) -> dict[str, Any]:
    before = await get_channel(conn, channel_id)
    if not before.get("last_test_ok"):
        raise ChannelNotVerified()
    check_channel_transition(before["admin_status"], ChannelAdminStatus.ACTIVE)
    async with conn.transaction():
        row = await channels_repo.set_admin_status(
            conn,
            channel_id,
            (before["admin_status"],),
            ChannelAdminStatus.ACTIVE,
            operator_id,
            ever_activated=True,
        )
        if row is None:
            raise Conflict("渠道状态已变化，请刷新后重试")
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "channel.activate",
                "resource_type": "channel",
                "resource_id": channel_id,
                "before_data": sanitize_snapshot(before),
                "after_data": sanitize_snapshot(row),
                "request_id": request_id,
            },
        )
    return row


async def disable_channel(
    conn: AsyncConnection,
    channel_id: str,
    *,
    operator_id: str,
    request_id: str = "",
) -> dict[str, Any]:
    before = await get_channel(conn, channel_id)
    check_channel_transition(before["admin_status"], ChannelAdminStatus.DISABLED)
    # 保护：停用会使某个已发布别名失去最后一个可用候选时拒绝，并列出受影响别名
    stranded = await channels_repo.list_aliases_losing_last_candidate(conn, channel_id)
    if stranded:
        raise Conflict(
            f"停用后将导致以下已发布模型别名失去最后一个可用候选：{join_names(stranded)}；"
            "请先为这些别名补充其他可用渠道的候选并重新发布，或先停用这些别名"
        )
    refs = await count_active_references(conn, channel_id)
    async with conn.transaction():
        row = await channels_repo.set_admin_status(
            conn, channel_id, (before["admin_status"],), ChannelAdminStatus.DISABLED, operator_id
        )
        if row is None:
            raise Conflict("渠道状态已变化，请刷新后重试")
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "channel.disable",
                "resource_type": "channel",
                "resource_id": channel_id,
                "before_data": sanitize_snapshot(before),
                "after_data": sanitize_snapshot(row),
                "request_id": request_id,
            },
        )
    out = dict(row)
    out["active_alias_references"] = refs
    return out


async def count_active_references(conn: AsyncConnection, channel_id: str) -> int:
    cur = await conn.execute(
        """SELECT count(*) AS n FROM channel_models cm
           JOIN model_upstream_routes r ON r.channel_model_id = cm.id AND r.deleted IS FALSE AND r.is_enabled
           JOIN model_aliases a ON a.id = r.alias_id AND a.deleted IS FALSE AND a.status = 'PUBLISHED'
           WHERE cm.channel_id = %s AND cm.deleted IS FALSE AND cm.is_enabled""",
        (channel_id,),
    )
    return (await cur.fetchone())["n"]


async def delete_channel(
    conn: AsyncConnection,
    channel_id: str,
    *,
    operator_id: str,
    request_id: str = "",
) -> None:
    before = await get_channel(conn, channel_id)
    if not channel_deletable(before["admin_status"], bool(before.get("ever_activated"))):
        raise Conflict("启用过的渠道不可删除（可停用）")
    async with conn.transaction():
        done = await channels_repo.soft_delete_channel(conn, channel_id, operator_id)
        if not done:
            raise Conflict("渠道不可删除或已被删除")
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "channel.delete",
                "resource_type": "channel",
                "resource_id": channel_id,
                "before_data": sanitize_snapshot(before),
                "request_id": request_id,
            },
        )


# ---- 渠道模型 ----


async def add_channel_model(
    conn: AsyncConnection,
    channel_id: str,
    *,
    values: dict[str, Any],
    operator_id: str,
) -> dict[str, Any]:
    await get_channel(conn, channel_id)
    values["channel_id"] = channel_id
    values["created_by_id"] = operator_id
    return await channels_repo.insert_channel_model(conn, values)


async def list_channel_models(conn: AsyncConnection, channel_id: str) -> list[dict[str, Any]]:
    await get_channel(conn, channel_id)
    return await channels_repo.list_channel_models(conn, channel_id)


async def update_channel_model(
    conn: AsyncConnection,
    model_id: str,
    *,
    version: int,
    changes: dict[str, Any],
    operator_id: str,
) -> dict[str, Any]:
    row = await channels_repo.update_channel_model(conn, model_id, version, changes, operator_id)
    if row is None:
        raise Conflict("版本冲突，请刷新后重试")
    return row


async def delete_channel_model(conn: AsyncConnection, model_id: str, *, operator_id: str) -> None:
    # 被任何别名候选引用时不允许删除（含编辑态）
    cur = await conn.execute(
        "SELECT count(*) AS n FROM model_upstream_routes WHERE channel_model_id = %s AND deleted IS FALSE",
        (model_id,),
    )
    if (await cur.fetchone())["n"] > 0:
        raise Conflict("该上游模型仍被别名候选引用，不能删除")
    done = await channels_repo.soft_delete_channel_model(conn, model_id, operator_id)
    if not done:
        raise NotFound(f"渠道模型 {model_id} 不存在")
