"""后台操作日志查询服务（/api/v1/admin/operation-logs）。"""

from __future__ import annotations

from typing import Any

from psycopg import AsyncConnection

from app.repositories import admin_logs_repo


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
