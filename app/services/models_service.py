"""模型别名服务：CRUD + 候选线路 + 发布 / 停用 / 回滚（修订不可变）。"""

from __future__ import annotations

from typing import Any

from lunz.core.errors import BadRequest, Conflict, NotFound
from psycopg import AsyncConnection

from app.domain.enums import AliasStatus
from app.errors import AliasHasNoCandidates
from app.repositories import admin_logs_repo, channels_repo, models_repo, pricing_repo
from app.repositories.admin_logs_repo import sanitize_snapshot


async def _validate_price_policy(conn: AsyncConnection, policy_id: str | None) -> None:
    """模型只能选择已发布的价格策略（原型：草稿与已停用不可选）。"""
    if not policy_id:
        return
    policy = await pricing_repo.find_policy(conn, policy_id)
    if policy is None:
        raise BadRequest("价格策略不存在")
    if policy["status"] != "PUBLISHED":
        raise BadRequest("只能选择已发布的价格策略")


async def create_alias(
    conn: AsyncConnection, *, values: dict[str, Any], operator_id: str, request_id: str = ""
) -> dict[str, Any]:
    existing = await models_repo.find_alias_by_name(conn, str(values["alias"]))
    if existing is not None:
        raise Conflict(f"别名 {values['alias']} 已存在")
    await _validate_price_policy(conn, values.get("price_policy_id"))
    values["created_by_id"] = operator_id
    async with conn.transaction():
        row = await models_repo.insert_alias(conn, values)
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "model_alias.create",
                "resource_type": "model_alias",
                "resource_id": row["id"],
                "after_data": sanitize_snapshot(row),
                "request_id": request_id,
            },
        )
    return row


async def list_aliases(
    conn: AsyncConnection, *, page: int, size: int, keyword: str = "", status: str = ""
) -> list[dict[str, Any]]:
    return await models_repo.list_aliases(conn, offset=(page - 1) * size, limit=size, keyword=keyword, status=status)


async def count_aliases(conn: AsyncConnection, *, keyword: str = "", status: str = "") -> int:
    return await models_repo.count_aliases(conn, keyword=keyword, status=status)


async def get_alias(conn: AsyncConnection, alias_id: str) -> dict[str, Any]:
    row = await models_repo.find_alias(conn, alias_id)
    if row is None:
        raise NotFound(f"模型别名 {alias_id} 不存在")
    return row


async def update_alias(
    conn: AsyncConnection,
    alias_id: str,
    *,
    version: int,
    changes: dict[str, Any],
    operator_id: str,
    request_id: str = "",
) -> dict[str, Any]:
    before = await get_alias(conn, alias_id)
    if "price_policy_id" in changes:
        # 已发布别名必须始终有计价策略：允许换绑，不允许解绑（否则新请求费用落空）
        if not changes["price_policy_id"] and before.get("status") == "PUBLISHED":
            raise BadRequest("已发布模型必须绑定价格策略，请先停用再解绑")
        await _validate_price_policy(conn, changes["price_policy_id"])
    async with conn.transaction():
        row = await models_repo.update_alias(conn, alias_id, version, changes, operator_id)
        if row is None:
            raise Conflict("版本冲突，请刷新后重试")
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "model_alias.update",
                "resource_type": "model_alias",
                "resource_id": alias_id,
                "before_data": sanitize_snapshot(before),
                "after_data": sanitize_snapshot(row),
                "request_id": request_id,
            },
        )
    return row


# ---- 候选线路（编辑态） ----


async def list_routes(conn: AsyncConnection, alias_id: str) -> list[dict[str, Any]]:
    await get_alias(conn, alias_id)
    return await models_repo.list_routes(conn, alias_id)


async def add_route(
    conn: AsyncConnection, alias_id: str, *, values: dict[str, Any], operator_id: str, request_id: str = ""
) -> dict[str, Any]:
    alias = await get_alias(conn, alias_id)
    model = await channels_repo.find_channel_model(conn, str(values["channel_model_id"]))
    if model is None:
        raise BadRequest("渠道模型不存在")
    if model["modality"] != alias["modality"]:
        raise BadRequest(f"类型不匹配：别名为 {alias['modality']}，上游模型为 {model['modality']}")
    values["alias_id"] = alias_id
    values["created_by_id"] = operator_id
    async with conn.transaction():
        row = await models_repo.insert_route(conn, values)
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "model_route.add",
                "resource_type": "model_alias",
                "resource_id": alias_id,
                "after_data": sanitize_snapshot(row),
                "request_id": request_id,
            },
        )
    return row


async def update_route(
    conn: AsyncConnection, route_id: str, *, version: int, changes: dict[str, Any], operator_id: str
) -> dict[str, Any]:
    row = await models_repo.update_route(conn, route_id, version, changes, operator_id)
    if row is None:
        raise Conflict("版本冲突，请刷新后重试")
    return row


async def delete_route(conn: AsyncConnection, route_id: str, *, operator_id: str) -> None:
    done = await models_repo.soft_delete_route(conn, route_id, operator_id)
    if not done:
        raise NotFound(f"候选线路 {route_id} 不存在")


# ---- 发布 / 停用 / 回滚 ----


async def _snapshot_candidates(conn: AsyncConnection, alias_id: str) -> list[dict[str, Any]]:
    """发布时快照候选：取编辑态启用线路，join 渠道与上游模型。"""
    cur = await conn.execute(
        """SELECT r.channel_model_id, r.priority, r.weight, cm.channel_id, cm.upstream_model
           FROM model_upstream_routes r
           JOIN channel_models cm ON cm.id = r.channel_model_id AND cm.deleted IS FALSE AND cm.is_enabled
           JOIN channels c ON c.id = cm.channel_id AND c.deleted IS FALSE AND c.admin_status = 'ACTIVE'
           WHERE r.alias_id = %s AND r.deleted IS FALSE AND r.is_enabled
           ORDER BY r.priority, r.id""",
        (alias_id,),
    )
    rows = await cur.fetchall()
    return [
        {
            "channel_model_id": row["channel_model_id"],
            "channel_id": row["channel_id"],
            "upstream_model": row["upstream_model"],
            "priority": row["priority"],
            "weight": row["weight"],
        }
        for row in rows
    ]


async def _lock_alias(conn: AsyncConnection, alias_id: str, version: int | None) -> dict[str, Any]:
    row = await models_repo.find_alias(conn, alias_id, for_update=True)
    if row is None:
        raise NotFound(f"模型别名 {alias_id} 不存在")
    if version is not None and row["version"] != version:
        raise Conflict("模型版本已变化，请刷新后重试")
    return row


async def publish_alias(
    conn: AsyncConnection,
    alias_id: str,
    *,
    operator_id: str,
    request_id: str = "",
    source_revision_id: str | None = None,
    version: int | None = None,
) -> dict[str, Any]:
    """发布：快照候选生成新修订并置为当前。事务内完成，快照监听到 NOTIFY 即时生效。"""
    async with conn.transaction():
        alias = await _lock_alias(conn, alias_id, version)
        if not alias.get("price_policy_id"):
            raise BadRequest("发布前必须选择计价策略（在编辑中绑定已发布的价格策略）")
        policy = await pricing_repo.find_policy(conn, str(alias["price_policy_id"]))
        if policy is None or policy["status"] != "PUBLISHED":
            raise BadRequest("绑定的价格策略不是已发布状态，请更换后发布")
        revision_no = await models_repo.next_revision_no(conn, alias_id)
        if source_revision_id:
            source = await models_repo.find_revision(conn, source_revision_id)
            if source is None or source["alias_id"] != alias_id:
                raise BadRequest("回滚来源修订不存在")
            candidates = source["candidates"]
            available = await models_repo.available_candidates(conn, [c["channel_model_id"] for c in candidates])
            if any((c["channel_model_id"], c["channel_id"], c["upstream_model"]) not in available for c in candidates):
                raise Conflict("历史修订中的渠道或模型已停用、删除或变更，请检查候选线路后重新发布")
        else:
            candidates = await _snapshot_candidates(conn, alias_id)
        if not candidates:
            raise AliasHasNoCandidates()
        revision = await models_repo.insert_revision(
            conn,
            {
                "alias_id": alias_id,
                "revision_no": revision_no,
                "candidates": candidates,
                "source_revision_id": source_revision_id,
                "published_by_id": operator_id,
            },
        )
        row = await models_repo.set_alias_status(
            conn, alias_id, AliasStatus.PUBLISHED, operator_id, current_revision_id=str(revision["id"])
        )
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "model_alias.rollback" if source_revision_id else "model_alias.publish",
                "resource_type": "model_alias",
                "resource_id": alias_id,
                "before_data": sanitize_snapshot(alias),
                "after_data": sanitize_snapshot(
                    {
                        **row,
                        "revision_no": revision_no,
                        "candidates": candidates,
                        "source_revision_id": source_revision_id,
                    }
                ),
                "request_id": request_id,
            },
        )
    return {**row, "revision": revision}


async def disable_alias(
    conn: AsyncConnection, alias_id: str, *, operator_id: str, request_id: str = "", version: int | None = None
) -> dict[str, Any]:
    async with conn.transaction():
        before = await _lock_alias(conn, alias_id, version)
        if before["status"] != AliasStatus.PUBLISHED:
            raise Conflict("只有已发布的别名可以停用")
        row = await models_repo.set_alias_status(conn, alias_id, AliasStatus.DISABLED, operator_id)
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "model_alias.disable",
                "resource_type": "model_alias",
                "resource_id": alias_id,
                "before_data": sanitize_snapshot(before),
                "after_data": sanitize_snapshot(row),
                "request_id": request_id,
            },
        )
    return row


async def list_revisions(conn: AsyncConnection, alias_id: str) -> list[dict[str, Any]]:
    await get_alias(conn, alias_id)
    return await models_repo.list_revisions(conn, alias_id)


async def delete_alias(conn: AsyncConnection, alias_id: str, *, operator_id: str, request_id: str = "") -> None:
    before = await get_alias(conn, alias_id)
    if before["status"] != AliasStatus.DRAFT:
        raise Conflict("只有草稿状态的别名可删除（已发布请停用）")
    async with conn.transaction():
        done = await models_repo.soft_delete_alias(conn, alias_id, operator_id)
        if not done:
            raise Conflict("别名不可删除")
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "model_alias.delete",
                "resource_type": "model_alias",
                "resource_id": alias_id,
                "before_data": sanitize_snapshot(before),
                "request_id": request_id,
            },
        )
