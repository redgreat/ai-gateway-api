"""API Key 服务：签发（明文仅此一次）/ 更新 / 启停 / 删除。"""

from __future__ import annotations

from typing import Any

from lunz.core.errors import Conflict, NotFound
from psycopg import AsyncConnection

from app.crypto import generate_api_key, hash_api_key, key_prefix_of
from app.gateway.key_auth import normalize_allowed_ips
from app.repositories import admin_logs_repo, keys_repo
from app.repositories.admin_logs_repo import sanitize_snapshot


async def create_key(
    conn: AsyncConnection,
    *,
    values: dict[str, Any],
    pepper: str,
    key_prefix: str,
    operator_id: str,
    request_id: str = "",
) -> dict[str, Any]:
    """签发 Key：返回行 + plaintext（仅此一次）。"""
    plaintext = generate_api_key(key_prefix)
    values["key_prefix"] = key_prefix_of(plaintext)
    values["key_hash"] = hash_api_key(plaintext, pepper)
    values["allowed_ips"] = normalize_allowed_ips(values.get("allowed_ips"))
    values["created_by_id"] = operator_id
    async with conn.transaction():
        row = await keys_repo.insert_key(conn, values)
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "api_key.create",
                "resource_type": "api_key",
                "resource_id": row["id"],
                "after_data": sanitize_snapshot(row),
                "request_id": request_id,
            },
        )
    return {**row, "plaintext": plaintext}


async def list_keys(
    conn: AsyncConnection,
    *,
    page: int,
    size: int,
    keyword: str = "",
    key_type: str = "",
    bound_system_id: str = "",
    status: str = "",
) -> list[dict[str, Any]]:
    return await keys_repo.list_keys(
        conn,
        offset=(page - 1) * size,
        limit=size,
        keyword=keyword,
        key_type=key_type,
        bound_system_id=bound_system_id,
        status=status,
    )


async def count_keys(
    conn: AsyncConnection, *, keyword: str = "", key_type: str = "", bound_system_id: str = "", status: str = ""
) -> int:
    return await keys_repo.count_keys(
        conn, keyword=keyword, key_type=key_type, bound_system_id=bound_system_id, status=status
    )


async def get_key(conn: AsyncConnection, key_id: str) -> dict[str, Any]:
    row = await keys_repo.find_key(conn, key_id)
    if row is None:
        raise NotFound(f"API Key {key_id} 不存在")
    return row


async def update_key(
    conn: AsyncConnection, key_id: str, *, version: int, changes: dict[str, Any], operator_id: str, request_id: str = ""
) -> dict[str, Any]:
    before = await get_key(conn, key_id)
    if "allowed_ips" in changes:
        changes["allowed_ips"] = normalize_allowed_ips(changes.get("allowed_ips"))
    async with conn.transaction():
        row = await keys_repo.update_key(conn, key_id, version, changes, operator_id)
        if row is None:
            raise Conflict("版本冲突，请刷新后重试")
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "api_key.update",
                "resource_type": "api_key",
                "resource_id": key_id,
                "before_data": sanitize_snapshot(before),
                "after_data": sanitize_snapshot(row),
                "request_id": request_id,
            },
        )
    return row


async def set_status(
    conn: AsyncConnection, key_id: str, *, status: str, version: int, operator_id: str, request_id: str = ""
) -> dict[str, Any]:
    before = await get_key(conn, key_id)
    async with conn.transaction():
        row = await keys_repo.set_key_status(conn, key_id, status, version, operator_id)
        if row is None:
            raise Conflict("版本冲突，请刷新后重试")
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "api_key.enable" if status == "ACTIVE" else "api_key.disable",
                "resource_type": "api_key",
                "resource_id": key_id,
                "before_data": sanitize_snapshot(before),
                "after_data": sanitize_snapshot(row),
                "request_id": request_id,
            },
        )
    return row


async def delete_key(conn: AsyncConnection, key_id: str, *, operator_id: str, request_id: str = "") -> None:
    before = await get_key(conn, key_id)
    if before["status"] != "DISABLED":
        raise Conflict("Key 须先停用才可删除")
    async with conn.transaction():
        done = await keys_repo.soft_delete_key(conn, key_id, operator_id)
        if not done:
            raise Conflict("Key 不可删除")
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "api_key.delete",
                "resource_type": "api_key",
                "resource_id": key_id,
                "before_data": sanitize_snapshot(before),
                "request_id": request_id,
            },
        )
