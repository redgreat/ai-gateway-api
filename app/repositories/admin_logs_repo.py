"""admin_operation_logs 数据访问：只增不改，与业务写同事务。"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from lunz.db.pool import DictConnection

from app.persistence.sqlutil import jb

LOG_COLS = (
    "id, staff_id, action, resource_type, resource_id, before_data, after_data, request_id, client_ip, created_at"
)


async def insert_operation_log(conn: DictConnection, values: dict[str, Any]) -> None:
    await conn.execute(
        """INSERT INTO admin_operation_logs (staff_id, action, resource_type, resource_id, before_data, after_data, request_id, client_ip)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
        (
            values["staff_id"],
            values["action"],
            values.get("resource_type"),
            values.get("resource_id"),
            jb(values.get("before_data")),
            jb(values.get("after_data")),
            values.get("request_id"),
            values.get("client_ip"),
        ),
    )


async def list_operation_logs(
    conn: DictConnection,
    *,
    offset: int,
    limit: int,
    resource_type: str = "",
    resource_id: str = "",
    staff_id: str = "",
) -> tuple[list[dict[str, Any]], int]:
    where = "WHERE TRUE"
    params: list[Any] = []
    if resource_type:
        where += " AND resource_type = %s"
        params.append(resource_type)
    if resource_id:
        where += " AND resource_id = %s"
        params.append(resource_id)
    if staff_id:
        where += " AND staff_id = %s"
        params.append(staff_id)
    cur = await conn.execute(f"SELECT count(*) AS total FROM admin_operation_logs {where}", params)
    total = (await cur.fetchone())["total"]
    cur = await conn.execute(
        f"SELECT {LOG_COLS} FROM admin_operation_logs {where} ORDER BY created_at DESC, id LIMIT %s OFFSET %s",
        [*params, limit, offset],
    )
    return list(await cur.fetchall()), total


def sanitize_snapshot(data: dict[str, Any] | None) -> dict[str, Any] | None:
    """快照脱敏：密钥列不落地。"""
    if data is None:
        return None
    hidden = {"secret_ciphertext", "key_hash"}
    out = {}
    for key, value in data.items():
        if key in hidden or isinstance(value, (bytes, memoryview)):
            out[key] = "***"
        elif hasattr(value, "isoformat"):
            out[key] = value.isoformat()
        elif isinstance(value, Decimal):
            out[key] = float(value)
        elif isinstance(value, dict):
            out[key] = sanitize_snapshot(value)
        elif isinstance(value, (list, tuple)):
            out[key] = list(value)
        else:
            out[key] = value
    return out
