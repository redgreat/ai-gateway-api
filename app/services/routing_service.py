"""路由策略服务：限额规则 CRUD + 立即关停 / 解除。"""

from __future__ import annotations

from typing import Any

from lunz.core.errors import Conflict, NotFound
from psycopg import AsyncConnection

from app.domain.rules import normalize_target_key
from app.repositories import admin_logs_repo, routing_repo
from app.repositories.admin_logs_repo import sanitize_snapshot


async def create_rule(
    conn: AsyncConnection, *, values: dict[str, Any], operator_id: str, request_id: str = ""
) -> dict[str, Any]:
    values["target_key"] = normalize_target_key(str(values["layer"]), dict(values["target"]))
    values["created_by_id"] = operator_id
    async with conn.transaction():
        row = await routing_repo.insert_rule(conn, values)
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "routing_rule.create",
                "resource_type": "routing_rule",
                "resource_id": row["id"],
                "after_data": sanitize_snapshot(row),
                "request_id": request_id,
            },
        )
    return row


async def list_rules(
    conn: AsyncConnection, *, page: int, size: int, layer: str = "", target_key: str = ""
) -> tuple[list[dict[str, Any]], int]:
    return await routing_repo.list_rules(conn, offset=(page - 1) * size, limit=size, layer=layer, target_key=target_key)


async def get_rule(conn: AsyncConnection, rule_id: str) -> dict[str, Any]:
    row = await routing_repo.find_rule(conn, rule_id)
    if row is None:
        raise NotFound(f"规则 {rule_id} 不存在")
    return row


async def update_rule(
    conn: AsyncConnection,
    rule_id: str,
    *,
    version: int,
    changes: dict[str, Any],
    operator_id: str,
    request_id: str = "",
) -> dict[str, Any]:
    before = await get_rule(conn, rule_id)
    async with conn.transaction():
        row = await routing_repo.update_rule(conn, rule_id, version, changes, operator_id)
        if row is None:
            raise Conflict("版本冲突，请刷新后重试")
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "routing_rule.update",
                "resource_type": "routing_rule",
                "resource_id": rule_id,
                "before_data": sanitize_snapshot(before),
                "after_data": sanitize_snapshot(row),
                "request_id": request_id,
            },
        )
    return row


async def delete_rule(conn: AsyncConnection, rule_id: str, *, operator_id: str, request_id: str = "") -> None:
    before = await get_rule(conn, rule_id)
    async with conn.transaction():
        done = await routing_repo.soft_delete_rule(conn, rule_id, operator_id)
        if not done:
            raise Conflict("规则不可删除")
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "routing_rule.delete",
                "resource_type": "routing_rule",
                "resource_id": rule_id,
                "before_data": sanitize_snapshot(before),
                "request_id": request_id,
            },
        )


# ---- 关停 ----


async def create_kill(
    conn: AsyncConnection, *, values: dict[str, Any], operator_id: str, request_id: str = ""
) -> dict[str, Any]:
    values["target_key"] = normalize_target_key(str(values["layer"]), dict(values["target"]))
    values["created_by_id"] = operator_id
    if await routing_repo.exists_active_kill(conn, str(values["layer"]), str(values["target_key"])):
        raise Conflict("该目标已存在生效中的关停")
    async with conn.transaction():
        row = await routing_repo.insert_kill(conn, values)
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "routing_kill.create",
                "resource_type": "routing_kill",
                "resource_id": row["id"],
                "after_data": sanitize_snapshot(row),
                "request_id": request_id,
            },
        )
    return row


async def list_kills(
    conn: AsyncConnection, *, page: int, size: int, status: str = ""
) -> tuple[list[dict[str, Any]], int]:
    return await routing_repo.list_kills(conn, offset=(page - 1) * size, limit=size, status=status)


async def lift_kill(conn: AsyncConnection, kill_id: str, *, operator_id: str, request_id: str = "") -> dict[str, Any]:
    before = await routing_repo.find_kill(conn, kill_id)
    if before is None:
        raise NotFound(f"关停 {kill_id} 不存在")
    if before["status"] != "ACTIVE":
        raise Conflict("该关停已解除")
    async with conn.transaction():
        row = await routing_repo.lift_kill(conn, kill_id, operator_id)
        if row is None:
            raise Conflict("该关停已解除")
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "routing_kill.lift",
                "resource_type": "routing_kill",
                "resource_id": kill_id,
                "before_data": sanitize_snapshot(before),
                "after_data": sanitize_snapshot(row),
                "request_id": request_id,
            },
        )
    return row
