"""账号服务：staff 列表 / 启停。"""

from __future__ import annotations

from typing import Any

from lunz.core.errors import Conflict, NotFound
from psycopg import AsyncConnection

from app.repositories import admin_logs_repo, staff_repo
from app.repositories.admin_logs_repo import sanitize_snapshot


async def list_staff(conn: AsyncConnection, *, page: int, size: int, keyword: str = "") -> list[dict[str, Any]]:
    return await staff_repo.list_staff(conn, offset=(page - 1) * size, limit=size, keyword=keyword)


async def count_staff(conn: AsyncConnection, *, keyword: str = "") -> int:
    return await staff_repo.count_staff(conn, keyword=keyword)


async def get_staff(conn: AsyncConnection, staff_id: str) -> dict[str, Any]:
    row = await staff_repo.find_staff_by_id(conn, staff_id)
    if row is None:
        raise NotFound(f"账号 {staff_id} 不存在")
    return row


async def set_status(
    conn: AsyncConnection, staff_id: str, *, status: str, version: int, operator_id: str, request_id: str = ""
) -> dict[str, Any]:
    before = await get_staff(conn, staff_id)
    if before["id"] == operator_id and status == "DISABLED":
        raise Conflict("不能停用自己的账号")
    async with conn.transaction():
        row = await staff_repo.set_staff_status(conn, staff_id, status, version, operator_id)
        if row is None:
            raise Conflict("版本冲突，请刷新后重试")
        if status == "DISABLED":
            # U07：员工停用/离职 → 其个人 Key 自动失效（快照侧另有状态兜底校验）
            from app.repositories import keys_repo

            disabled = await keys_repo.disable_personal_keys_of_staff(conn, staff_id, operator_id)
            if disabled:
                import logging

                logging.getLogger("aigw.staff").info("员工 %s 停用，联动禁用个人 Key %d 把", staff_id, disabled)
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "staff.enable" if status == "ACTIVE" else "staff.disable",
                "resource_type": "staff",
                "resource_id": staff_id,
                "before_data": sanitize_snapshot(before),
                "after_data": sanitize_snapshot(row),
                "request_id": request_id,
            },
        )
    return row


async def list_operation_logs(
    conn: AsyncConnection, *, page: int, size: int, resource_type: str = "", resource_id: str = "", staff_id: str = ""
) -> list[dict[str, Any]]:
    return await admin_logs_repo.list_operation_logs(
        conn,
        offset=(page - 1) * size,
        limit=size,
        resource_type=resource_type,
        resource_id=resource_id,
        staff_id=staff_id,
    )


async def count_operation_logs(
    conn: AsyncConnection, *, resource_type: str = "", resource_id: str = "", staff_id: str = ""
) -> int:
    return await admin_logs_repo.count_operation_logs(
        conn, resource_type=resource_type, resource_id=resource_id, staff_id=staff_id
    )
