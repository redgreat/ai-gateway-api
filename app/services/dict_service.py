"""字典服务：类型/字典项 CRUD + 审计。is_system 内置字典禁删项、禁改 value。"""

from __future__ import annotations

from typing import Any

from lunz.core.errors import Conflict, Forbidden, NotFound
from psycopg import AsyncConnection

from app.repositories import admin_logs_repo, dict_repo
from app.repositories.admin_logs_repo import sanitize_snapshot


async def list_types(conn: AsyncConnection, *, page: int, size: int, keyword: str = "") -> list[dict[str, Any]]:
    return await dict_repo.list_types(conn, offset=(page - 1) * size, limit=size, keyword=keyword)


async def count_types(conn: AsyncConnection, *, keyword: str = "") -> int:
    return await dict_repo.count_types(conn, keyword=keyword)


async def create_type(
    conn: AsyncConnection, *, values: dict[str, Any], operator_id: str, request_id: str = ""
) -> dict[str, Any]:
    if await dict_repo.find_type(conn, str(values["type_code"])) is not None:
        raise Conflict(f"字典类型 {values['type_code']} 已存在")
    values["created_by_id"] = operator_id
    async with conn.transaction():
        row = await dict_repo.insert_type(conn, values)
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "dict_type.create",
                "resource_type": "dict_type",
                "resource_id": row["id"],
                "after_data": sanitize_snapshot(row),
                "request_id": request_id,
            },
        )
    return row


async def update_type(
    conn: AsyncConnection,
    type_code: str,
    *,
    values: dict[str, Any],
    version: int,
    operator_id: str,
    request_id: str = "",
) -> dict[str, Any]:
    before = await dict_repo.find_type(conn, type_code)
    if before is None:
        raise NotFound(f"字典类型 {type_code} 不存在")
    async with conn.transaction():
        row = await dict_repo.update_type(
            conn,
            type_code,
            type_name=str(values["type_name"]),
            remark=values.get("remark"),
            status=str(values.get("status", before["status"])),
            operator_id=operator_id,
            version=version,
        )
        if row is None:
            raise Conflict("并发冲突，请刷新后重试")
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "dict_type.update",
                "resource_type": "dict_type",
                "resource_id": row["id"],
                "before_data": sanitize_snapshot(before),
                "after_data": sanitize_snapshot(row),
                "request_id": request_id,
            },
        )
    return row


async def list_items(conn: AsyncConnection, type_code: str) -> list[dict[str, Any]]:
    if await dict_repo.find_type(conn, type_code) is None:
        raise NotFound(f"字典类型 {type_code} 不存在")
    return await dict_repo.list_items(conn, type_code)


async def list_enabled_items(conn: AsyncConnection, type_code: str) -> list[dict[str, Any]]:
    """启用项（下拉数据源）；类型不存在返回空而不报错——前端容错。"""
    return await dict_repo.list_enabled_items(conn, type_code)


async def create_item(
    conn: AsyncConnection, type_code: str, *, values: dict[str, Any], operator_id: str, request_id: str = ""
) -> dict[str, Any]:
    type_row = await dict_repo.find_type(conn, type_code)
    if type_row is None:
        raise NotFound(f"字典类型 {type_code} 不存在")
    values["type_code"] = type_code
    values["created_by_id"] = operator_id
    async with conn.transaction():
        row = await dict_repo.insert_item(conn, values)
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "dict_item.create",
                "resource_type": "dict_item",
                "resource_id": row["id"],
                "after_data": sanitize_snapshot(row),
                "request_id": request_id,
            },
        )
    return row


async def update_item(
    conn: AsyncConnection,
    item_id: str,
    *,
    values: dict[str, Any],
    version: int,
    operator_id: str,
    request_id: str = "",
) -> dict[str, Any]:
    before = await dict_repo.find_item(conn, item_id)
    if before is None:
        raise NotFound("字典项不存在")
    type_row = await dict_repo.find_type(conn, before["type_code"])
    value_changed = str(values.get("item_value", before["item_value"])) != before["item_value"]
    if type_row is not None and type_row["is_system"] and value_changed:
        raise Forbidden("内置字典项禁止修改取值（只能改显示名/排序/状态）")
    async with conn.transaction():
        row = await dict_repo.update_item(conn, item_id, values, operator_id, version)
        if row is None:
            raise Conflict("并发冲突，请刷新后重试")
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "dict_item.update",
                "resource_type": "dict_item",
                "resource_id": row["id"],
                "before_data": sanitize_snapshot(before),
                "after_data": sanitize_snapshot(row),
                "request_id": request_id,
            },
        )
    return row


async def delete_item(conn: AsyncConnection, item_id: str, *, operator_id: str, request_id: str = "") -> None:
    before = await dict_repo.find_item(conn, item_id)
    if before is None:
        raise NotFound("字典项不存在")
    type_row = await dict_repo.find_type(conn, before["type_code"])
    if type_row is not None and type_row["is_system"]:
        raise Forbidden("内置字典项禁止删除（可停用）")
    async with conn.transaction():
        await dict_repo.soft_delete_item(conn, item_id, operator_id)
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "dict_item.delete",
                "resource_type": "dict_item",
                "resource_id": item_id,
                "before_data": sanitize_snapshot(before),
                "request_id": request_id,
            },
        )
