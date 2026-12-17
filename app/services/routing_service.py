"""路由策略服务：限额规则 CRUD + 立即关停 / 解除。"""

from __future__ import annotations

from typing import Any

from lunz.core.errors import Conflict, NotFound
from psycopg import AsyncConnection

from app.domain.rules import normalize_target_key
from app.repositories import admin_logs_repo, models_repo, routing_repo, systems_repo
from app.repositories.admin_logs_repo import sanitize_snapshot


async def _validate_rule_target(conn: AsyncConnection, layer: str, target: dict[str, Any]) -> None:
    """规则对象引用校验（原型：模型别名取自模型页、系统取自系统对接已登记；模块/使用人自报不校验）。"""
    from lunz.core.errors import BadRequest

    if layer == "MODEL" and await models_repo.find_alias_by_name(conn, str(target.get("alias") or "")) is None:
        raise BadRequest(f"模型别名 {target.get('alias')} 不存在")
    system_code = str(target.get("system_code") or "")
    if system_code and await systems_repo.find_system_by_code(conn, system_code) is None:
        raise BadRequest(f"系统 {system_code} 未在系统对接登记")


async def create_rule(
    conn: AsyncConnection, *, values: dict[str, Any], operator_id: str, request_id: str = ""
) -> dict[str, Any]:
    values["target_key"] = normalize_target_key(str(values["layer"]), dict(values["target"]))
    await _validate_rule_target(conn, str(values["layer"]), dict(values["target"]))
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
) -> list[dict[str, Any]]:
    return await routing_repo.list_rules(conn, offset=(page - 1) * size, limit=size, layer=layer, target_key=target_key)


async def count_rules(conn: AsyncConnection, *, layer: str = "", target_key: str = "") -> int:
    return await routing_repo.count_rules(conn, layer=layer, target_key=target_key)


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


async def list_kills(conn: AsyncConnection, *, page: int, size: int, status: str = "") -> list[dict[str, Any]]:
    return await routing_repo.list_kills(conn, offset=(page - 1) * size, limit=size, status=status)


async def count_kills(conn: AsyncConnection, *, status: str = "") -> int:
    return await routing_repo.count_kills(conn, status=status)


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


# ---- 试算与用量（运行时组件计算，不走库） ----


def resolve_trial_rules(
    snapshot: Any,
    *,
    alias: str = "",
    system_code: str = "",
    module: str = "",
    user: str = "",
    key_prefix: str = "",
) -> list[dict[str, Any]]:
    """按运行时同一条目解析适用规则（取最严全层 + 默认兜底 + Key 覆盖）。"""
    from app.domain.rules import rate_limit_lookup_keys
    from app.gateway.pipeline import _apply_key_overrides

    lookup = rate_limit_lookup_keys(
        alias=alias or None,
        system_code=system_code or None,
        module=module or None,
        user=user or None,
        key_prefix=key_prefix or None,
    )
    rules = snapshot.rules_for(lookup)
    if key_prefix:
        # 快照反查 Key 的 override（按前缀扫描，管理面低频操作可接受）
        for row in snapshot._keys_by_hash.values():
            if row.get("key_prefix") == key_prefix:
                from app.gateway.key_auth import KeyIdentity

                raw_ips = row.get("allowed_ips") or []
                identity = KeyIdentity(
                    key_id=str(row["id"]),
                    key_prefix=key_prefix,
                    owner_type=str(row.get("owner_type") or ""),
                    key_type=str(row.get("key_type") or ""),
                    bound_system_id=row.get("bound_system_id"),
                    bound_staff_id=row.get("bound_staff_id"),
                    bound_employee_no=row.get("bound_employee_no"),
                    rpm_override=row.get("rpm_override"),
                    tpm_override=row.get("tpm_override"),
                    system_code=None,
                    allowed_ips=[str(item) for item in raw_ips] if isinstance(raw_ips, list) else [],
                )
                rules = _apply_key_overrides(rules, identity)
                break
    return rules


async def trial_calc(
    snapshot: Any,
    limiter: Any,
    *,
    alias: str = "",
    system_code: str = "",
    module: str = "",
    user: str = "",
    key_prefix: str = "",
) -> list[dict[str, Any]]:
    """生效上限试算：同 (metric, window) 一组，列出各层命中规则 + 当前用量 + 生效上限（取最严）。"""
    rules = resolve_trial_rules(
        snapshot, alias=alias, system_code=system_code, module=module, user=user, key_prefix=key_prefix
    )
    combos: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for rule in rules:
        usage = 0.0
        try:
            usage = await limiter.read_usage(rule)
        except Exception:  # noqa: BLE001 - 试算是只读展示，单规则读取失败不拖垮整体
            usage = 0.0
        combos.setdefault((rule["metric"], rule["window_unit"]), []).append(
            {
                "layer": rule["layer"],
                "target_key": rule["target_key"],
                "threshold": float(rule["threshold"]),
                "action": rule["action"],
                "usage": usage,
                "is_default": rule["layer"] == "GLOBAL_DEFAULT",
            }
        )
    items = []
    metric_order = {"RPM": 0, "TPM": 1, "REQUESTS": 2, "TOKENS": 3, "COST": 4}
    for (metric, window_unit), rows in sorted(combos.items(), key=lambda kv: (metric_order.get(kv[0][0], 9), kv[0][1])):
        # 生效上限只在强制规则（REJECT/CIRCUIT_BREAK）上取最严；ALERT 只告警不约束调用
        enforcing = [row for row in rows if row["action"] != "ALERT"]
        effective = min(enforcing, key=lambda row: row["threshold"]) if enforcing else None
        items.append(
            {
                "metric": metric,
                "window_unit": window_unit,
                "rules": sorted(rows, key=lambda row: row["threshold"]),
                "effective": effective,
            }
        )
    return items


async def batch_usage(limiter: Any, rules: list[dict[str, Any]]) -> dict[str, float]:
    """规则列表当前用量批量读取：{rule_id 或 target_key 组合键: usage}。故障行静默为 0。"""
    out: dict[str, float] = {}
    for rule in rules:
        try:
            out[str(rule["id"])] = await limiter.read_usage(rule)
        except Exception:  # noqa: BLE001
            out[str(rule["id"])] = 0.0
    return out
