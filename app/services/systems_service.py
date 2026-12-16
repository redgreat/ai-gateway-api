"""系统对接服务：integrated_systems CRUD + system_modules 查询 / 登记。"""

from __future__ import annotations

from typing import Any

from lunz.core.errors import Conflict, NotFound
from psycopg import AsyncConnection

from app.repositories import admin_logs_repo, systems_repo
from app.repositories.admin_logs_repo import sanitize_snapshot


async def create_system(
    conn: AsyncConnection, *, values: dict[str, Any], operator_id: str, request_id: str = ""
) -> dict[str, Any]:
    existing = await systems_repo.find_system_by_code(conn, str(values["system_code"]))
    if existing is not None:
        raise Conflict(f"系统编码 {values['system_code']} 已存在")
    values["created_by_id"] = operator_id
    async with conn.transaction():
        row = await systems_repo.insert_system(conn, values)
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "system.create",
                "resource_type": "system",
                "resource_id": row["id"],
                "after_data": sanitize_snapshot(row),
                "request_id": request_id,
            },
        )
    return row


async def list_systems(conn: AsyncConnection, *, page: int, size: int, keyword: str = "") -> list[dict[str, Any]]:
    return await systems_repo.list_systems(conn, offset=(page - 1) * size, limit=size, keyword=keyword)


async def count_systems(conn: AsyncConnection, *, keyword: str = "") -> int:
    return await systems_repo.count_systems(conn, keyword=keyword)


async def get_system(conn: AsyncConnection, system_id: str) -> dict[str, Any]:
    row = await systems_repo.find_system(conn, system_id)
    if row is None:
        raise NotFound(f"系统 {system_id} 不存在")
    return row


async def update_system(
    conn: AsyncConnection,
    system_id: str,
    *,
    version: int,
    changes: dict[str, Any],
    operator_id: str,
    request_id: str = "",
) -> dict[str, Any]:
    before = await get_system(conn, system_id)
    async with conn.transaction():
        row = await systems_repo.update_system(conn, system_id, version, changes, operator_id)
        if row is None:
            raise Conflict("版本冲突，请刷新后重试")
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "system.update",
                "resource_type": "system",
                "resource_id": system_id,
                "before_data": sanitize_snapshot(before),
                "after_data": sanitize_snapshot(row),
                "request_id": request_id,
            },
        )
    return row


async def set_status(
    conn: AsyncConnection, system_id: str, *, status: str, version: int, operator_id: str, request_id: str = ""
) -> dict[str, Any]:
    before = await get_system(conn, system_id)
    if before["status"] == status:
        return before
    async with conn.transaction():
        row = await systems_repo.set_system_status(conn, system_id, status, version, operator_id)
        if row is None:
            raise Conflict("版本冲突，请刷新后重试")
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "system.enable" if status == "ACTIVE" else "system.disable",
                "resource_type": "system",
                "resource_id": system_id,
                "before_data": sanitize_snapshot(before),
                "after_data": sanitize_snapshot(row),
                "request_id": request_id,
            },
        )
    return row


async def delete_system(conn: AsyncConnection, system_id: str, *, operator_id: str, request_id: str = "") -> None:
    before = await get_system(conn, system_id)
    if before["status"] != "DISABLED":
        raise Conflict("系统须先停用才可删除")
    # 有 Key 绑定时不允许删除
    cur = await conn.execute(
        "SELECT count(*) AS n FROM api_keys WHERE bound_system_id = %s AND deleted IS FALSE",
        (system_id,),
    )
    if (await cur.fetchone())["n"] > 0:
        raise Conflict("系统仍有绑定的 API Key，不能删除")
    async with conn.transaction():
        done = await systems_repo.soft_delete_system(conn, system_id, operator_id)
        if not done:
            raise Conflict("系统不可删除")
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "system.delete",
                "resource_type": "system",
                "resource_id": system_id,
                "before_data": sanitize_snapshot(before),
                "request_id": request_id,
            },
        )


async def list_modules(conn: AsyncConnection, system_code: str = "") -> list[dict[str, Any]]:
    return await systems_repo.list_modules(conn, system_code)


async def set_module_registered(conn: AsyncConnection, module_id: str, *, registered: bool) -> dict[str, Any]:
    row = await systems_repo.set_module_registered(conn, module_id, registered)
    if row is None:
        raise NotFound(f"模块 {module_id} 不存在")
    return row
