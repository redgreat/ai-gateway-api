"""价格策略服务：CRUD + 草稿/发布/停用状态机 + 改价版本冻结。

规则（原型 price-policy.html）：
- 草稿：模型不可选，可改可删；发布时校验时段网格完整
- 已发布：模型可选；每次改价生成新版本，历史费用按命中版本冻结；不能退回草稿
- 已停用：模型不可选，历史费用不变；有模型使用时不能停用
- 失败/超时/未返回用量不计费、流中断按已产出计费标记待核对——行为固定，不在策略上配置
"""

from __future__ import annotations

from typing import Any

from lunz.core.errors import BadRequest, Conflict, NotFound
from psycopg import AsyncConnection

from app.domain.pricing import validate_periods
from app.persistence.sqlutil import jb
from app.repositories import admin_logs_repo, pricing_repo
from app.repositories.admin_logs_repo import sanitize_snapshot


async def create_policy(
    conn: AsyncConnection, *, values: dict[str, Any], operator_id: str, request_id: str = ""
) -> dict[str, Any]:
    if await pricing_repo.find_policy_by_name(conn, str(values["name"])) is not None:
        raise Conflict(f"策略名 {values['name']} 已存在")
    periods = validate_periods(values["periods"])
    values["created_by_id"] = operator_id
    async with conn.transaction():
        row = await pricing_repo.insert_policy(conn, values)
        # 草稿也先存 v1 网格：发布后改价才递增版本；草稿期编辑原地覆盖
        version = await pricing_repo.insert_version(
            conn, {"policy_id": row["id"], "version_no": 1, "periods": periods, "created_by_id": operator_id}
        )
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "price_policy.create",
                "resource_type": "price_policy",
                "resource_id": row["id"],
                "after_data": sanitize_snapshot({**row, "periods": periods}),
                "request_id": request_id,
            },
        )
    return {**row, "periods": periods, "current_version_no": None, "versions": [version]}


async def list_policies(
    conn: AsyncConnection, *, page: int, size: int, keyword: str = "", status: str = ""
) -> tuple[list[dict[str, Any]], int]:
    rows, total = await pricing_repo.list_policies(
        conn, offset=(page - 1) * size, limit=size, keyword=keyword, status=status
    )
    out = []
    for row in rows:
        version = None
        if row.get("current_version_id"):
            version = await pricing_repo.find_version(conn, row["current_version_id"])
        elif row["status"] == "DRAFT":
            versions = await pricing_repo.list_versions(conn, row["id"])
            version = versions[0] if versions else None
        out.append(
            {
                **row,
                "current_version_no": version["version_no"] if version else None,
                "model_count": await pricing_repo.count_models_using(conn, row["id"]),
            }
        )
    return out, total


async def get_policy(conn: AsyncConnection, policy_id: str) -> dict[str, Any]:
    row = await pricing_repo.find_policy(conn, policy_id)
    if row is None:
        raise NotFound(f"价格策略 {policy_id} 不存在")
    versions = await pricing_repo.list_versions(conn, policy_id)
    current = next((v for v in versions if v["id"] == row.get("current_version_id")), None)
    # 草稿：编辑对象是最高版本；已发布：current_version_id 指向生效版本
    display = current or (versions[0] if versions else None)
    return {
        **row,
        "versions": versions,
        "periods": display["periods"] if display else [],
        "current_version_no": display["version_no"] if display else None,
        "model_count": await pricing_repo.count_models_using(conn, policy_id),
    }


async def update_policy(
    conn: AsyncConnection,
    policy_id: str,
    *,
    version: int,
    changes: dict[str, Any],
    operator_id: str,
    request_id: str = "",
) -> dict[str, Any]:
    before = await get_policy(conn, policy_id)
    if before["status"] == "DISABLED":
        raise Conflict("已停用策略不可编辑")
    new_periods = changes.get("periods")
    if new_periods is not None:
        changes["periods"] = validate_periods(new_periods)
    async with conn.transaction():
        head_changes = {k: v for k, v in changes.items() if k in ("name", "remark")}
        if head_changes.get("name") and head_changes["name"] != before["name"]:
            dup = await pricing_repo.find_policy_by_name(conn, str(head_changes["name"]))
            if dup is not None and dup["id"] != policy_id:
                raise Conflict(f"策略名 {head_changes['name']} 已存在")
        row = await pricing_repo.update_policy(
            conn, policy_id, version, head_changes or {"name": before["name"]}, operator_id
        )
        if row is None:
            raise Conflict("版本冲突，请刷新后重试")

        if new_periods is not None:
            if before["status"] == "DRAFT":
                # 草稿：原地覆盖最高版本网格（未发布无历史费用，无需冻结）
                latest = (await pricing_repo.list_versions(conn, policy_id))[0]
                await conn.execute(
                    "UPDATE price_policy_versions SET periods = %s WHERE id = %s",
                    (jb(changes["periods"]), latest["id"]),
                )
            else:
                # 已发布：改价生成新版本并切换生效指针（历史费用按命中版本冻结）
                version_no = await pricing_repo.next_version_no(conn, policy_id)
                new_version = await pricing_repo.insert_version(
                    conn,
                    {
                        "policy_id": policy_id,
                        "version_no": version_no,
                        "periods": changes["periods"],
                        "created_by_id": operator_id,
                    },
                )
                row = await pricing_repo.update_policy(
                    conn, policy_id, row["version"], {"current_version_id": new_version["id"]}, operator_id
                )
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "price_policy.update",
                "resource_type": "price_policy",
                "resource_id": policy_id,
                "before_data": sanitize_snapshot({"name": before["name"], "periods": before.get("periods")}),
                "after_data": sanitize_snapshot({**head_changes, "periods": changes.get("periods")}),
                "request_id": request_id,
            },
        )
    return await get_policy(conn, policy_id)


async def publish_policy(
    conn: AsyncConnection, policy_id: str, *, version: int, operator_id: str, request_id: str = ""
) -> dict[str, Any]:
    before = await get_policy(conn, policy_id)
    if before["status"] == "PUBLISHED":
        raise Conflict("策略已是发布状态")
    if before["status"] == "DISABLED":
        raise Conflict("已停用策略不能重新发布，请新建策略")
    async with conn.transaction():
        latest = (await pricing_repo.list_versions(conn, policy_id))[0]
        row = await pricing_repo.update_policy(
            conn,
            policy_id,
            version,
            {"status": "PUBLISHED", "current_version_id": latest["id"]},
            operator_id,
        )
        if row is None:
            raise Conflict("版本冲突，请刷新后重试")
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "price_policy.publish",
                "resource_type": "price_policy",
                "resource_id": policy_id,
                "after_data": sanitize_snapshot({**row, "version_no": latest["version_no"]}),
                "request_id": request_id,
            },
        )
    return await get_policy(conn, policy_id)


async def disable_policy(
    conn: AsyncConnection, policy_id: str, *, version: int, operator_id: str, request_id: str = ""
) -> dict[str, Any]:
    before = await get_policy(conn, policy_id)
    if before["status"] != "PUBLISHED":
        raise Conflict("只有已发布的策略可以停用")
    if await pricing_repo.count_models_using(conn, policy_id) > 0:
        raise Conflict("有模型正在使用该策略，请先在模型页更换策略")
    async with conn.transaction():
        row = await pricing_repo.update_policy(conn, policy_id, version, {"status": "DISABLED"}, operator_id)
        if row is None:
            raise Conflict("版本冲突，请刷新后重试")
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "price_policy.disable",
                "resource_type": "price_policy",
                "resource_id": policy_id,
                "before_data": sanitize_snapshot({"status": before["status"]}),
                "after_data": sanitize_snapshot({"status": "DISABLED"}),
                "request_id": request_id,
            },
        )
    return await get_policy(conn, policy_id)


async def delete_policy(conn: AsyncConnection, policy_id: str, *, operator_id: str, request_id: str = "") -> None:
    before = await get_policy(conn, policy_id)
    if before["status"] != "DRAFT":
        raise BadRequest("只有草稿策略可以删除")
    async with conn.transaction():
        done = await pricing_repo.soft_delete_policy(conn, policy_id, operator_id)
        if not done:
            raise Conflict("策略不可删除")
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "price_policy.delete",
                "resource_type": "price_policy",
                "resource_id": policy_id,
                "before_data": sanitize_snapshot({"name": before["name"]}),
                "request_id": request_id,
            },
        )


async def list_published_options(conn: AsyncConnection) -> list[dict[str, Any]]:
    """模型页下拉：已发布策略（id + name）。"""
    rows, _ = await pricing_repo.list_policies(conn, offset=0, limit=500, status="PUBLISHED")
    return [{"id": row["id"], "name": row["name"]} for row in rows]
