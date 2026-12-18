"""账号服务：staff 列表 / 启停 / 部门同步。"""

from __future__ import annotations

import logging
from typing import Any

from lunz.core.errors import Conflict, NotFound
from lunz.ucs.client import UcsClient
from psycopg import AsyncConnection

from app.repositories import admin_logs_repo, keys_repo, staff_repo
from app.repositories.admin_logs_repo import sanitize_snapshot
from app.services.ucs_user import fetch_user_detail, users_api_base

logger = logging.getLogger("aigw.staff")


async def _sync_one_department(
    conn: AsyncConnection, row: dict[str, Any], *, http_client: Any, base: str, token: str
) -> None:
    """单行部门同步：有 UCS 绑定拉用户详情，无绑定直接标记已同步无部门。"""
    staff_id = str(row["id"])
    binding = await staff_repo.find_binding_by_staff(conn, staff_id)
    if binding is None:
        # 本地预置 / 未绑定 UCS 的账号：落空串标记已判定，避免每次列表重复查库
        await staff_repo.sync_staff_department(conn, staff_id, "")
        row["department"] = ""
        return
    detail = await fetch_user_detail(
        http_client,
        base=base,
        ucs_user_id=str(binding.get("external_id") or ""),
        authorization=f"Bearer {token}",
    )
    if detail is None:
        return  # 拉取失败：不落库，下次列表再试
    department = str(detail.get("departmentName") or "").strip()
    await staff_repo.sync_staff_department(conn, staff_id, department)
    row["department"] = department


async def _sync_departments(
    conn: AsyncConnection, rows: list[dict[str, Any]], *, http_client: Any = None, settings: Any = None
) -> None:
    """部门为空（未同步）的行从用户中心用户详情拉 departmentName 并落库。

    - 拉取失败：不落库，下次列表再试
    - UCS 无部门 / 无绑定：落库空串标记已同步，避免每次列表重复拉取
    - 任何异常只告警，不影响列表返回
    """
    if http_client is None or settings is None:
        return
    missing = [row for row in rows if row.get("department") is None]
    if not missing:
        return
    try:
        ucs = UcsClient(
            http_client,
            token_endpoint=settings.ucs.token_url,
            menus_url=settings.ucs.menus_url,
            client_id=settings.ucs.client_id,
            client_secret=settings.ucs.client_secret,
            scopes=settings.ucs.scopes,
        )
        token = str((await ucs.client_credentials()).get("access_token") or "")
        if not token:
            logger.warning("人员部门同步跳过：未取得应用令牌")
            return
        base = users_api_base(settings.ucs.menus_url)
        for row in missing:
            try:
                await _sync_one_department(conn, row, http_client=http_client, base=base, token=token)
            except Exception as exc:  # noqa: BLE001 - 单行失败不影响其余行
                logger.warning("人员部门同步失败 staff_id=%s err=%s", row.get("id"), exc)
    except Exception as exc:  # noqa: BLE001 - 同步失败不影响列表
        logger.warning("人员部门同步失败 err=%s", exc)


async def list_staff(
    conn: AsyncConnection,
    *,
    page: int,
    size: int,
    keyword: str = "",
    http_client: Any = None,
    settings: Any = None,
) -> list[dict[str, Any]]:
    rows = await staff_repo.list_staff(conn, offset=(page - 1) * size, limit=size, keyword=keyword)
    await _sync_departments(conn, rows, http_client=http_client, settings=settings)
    return rows


async def count_staff(conn: AsyncConnection, *, keyword: str = "") -> int:
    return await staff_repo.count_staff(conn, keyword=keyword)


async def get_staff(
    conn: AsyncConnection,
    staff_id: str,
    *,
    http_client: Any = None,
    settings: Any = None,
) -> dict[str, Any]:
    row = await staff_repo.find_staff_by_id(conn, staff_id)
    if row is None:
        raise NotFound(f"账号 {staff_id} 不存在")
    await _sync_departments(conn, [row], http_client=http_client, settings=settings)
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
            disabled = await keys_repo.disable_personal_keys_for_staff(conn, staff_id, operator_id)
            if disabled:
                logger.info("员工 %s 停用，联动禁用个人 Key %d 把", staff_id, disabled)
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
