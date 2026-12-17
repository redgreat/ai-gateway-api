"""预警服务：企业微信群机器人发送 + 对象 CRUD + 日志留痕。

发送语义：每次发送（含测试）都写 alert_send_logs（快照对象名/渠道响应）；
发送失败不抛给调用方任务——预警通道故障不能再影响业务链路，失败在日志里可见。
"""

from __future__ import annotations

import logging
import re
from typing import Any

import httpx
from lunz.core.errors import Conflict, NotFound, ValidationFailed
from psycopg import AsyncConnection

from app.repositories import admin_logs_repo, alerts_repo
from app.repositories.admin_logs_repo import sanitize_snapshot

logger = logging.getLogger("aigw.alert")

_WECOM_WEBHOOK_BASE = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key="
_WEBHOOK_KEY_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{8,128}$")


def extract_wecom_key(target: str) -> str:
    """渠道目标规整：支持粘贴完整 webhook 地址（自动提取 key）或裸 key。"""
    text = target.strip()
    if "key=" in text:
        text = text.split("key=", 1)[1].split("&", 1)[0]
    if not _WEBHOOK_KEY_PATTERN.match(text):
        raise ValidationFailed(fields={"target": "企业微信群机器人 key 格式非法（或粘贴完整 webhook 地址）"})
    return text


# ---- 发送 ----


async def send_wecom_text(client: httpx.AsyncClient, *, webhook_key: str, content: str) -> tuple[bool, str]:
    """发送企业微信群机器人文本。返回 (成功与否, 渠道响应摘要)。"""
    url = f"{_WECOM_WEBHOOK_BASE}{webhook_key}"
    try:
        resp = await client.post(url, json={"msgtype": "text", "text": {"content": content}}, timeout=10.0)
    except Exception as exc:  # noqa: BLE001 - 网络故障即失败，响应摘要记类型
        return False, f"请求异常：{type(exc).__name__}"
    body_text = resp.text[:500]
    if resp.status_code != 200:
        return False, f"HTTP {resp.status_code}：{body_text}"
    try:
        data = resp.json()
    except ValueError:
        return False, f"响应非 JSON：{body_text}"
    if data.get("errcode") == 0:
        return True, "ok"
    return False, f"errcode={data.get('errcode')} {data.get('errmsg', '')}"[:500]


async def send_alert(
    conn: AsyncConnection,
    client: httpx.AsyncClient,
    *,
    alert_type: str,
    content: str,
    sender: dict[str, Any] | None = None,
) -> int:
    """向对象发送预警并留痕。sender 为空时发向全部启用对象（预警任务用）。

    返回成功发送数。每次发送（无论成败）都写 alert_send_logs。
    """
    if sender is not None:
        targets = [sender]
    else:
        targets = await alerts_repo.list_enabled_senders(conn)
    if not targets:
        logger.warning("预警发送无可用对象（全部停用或未配置）：%s", alert_type)
        return 0
    sent = 0
    for target in targets:
        ok, response = await send_wecom_text(client, webhook_key=target["target"], content=content)
        await alerts_repo.insert_send_log(
            conn,
            {
                "sender_id": target["id"],
                "sender_name": target["name"],
                "channel_type": target["channel_type"],
                "alert_type": alert_type,
                "content": content,
                "status": "SUCCESS" if ok else "FAILED",
                "response": response,
            },
        )
        if ok:
            sent += 1
        else:
            logger.warning("预警发送失败：%s → %s：%s", alert_type, target["name"], response)
    return sent


# ---- 对象 CRUD ----


async def create_sender(
    conn: AsyncConnection, *, values: dict[str, Any], operator_id: str, request_id: str = ""
) -> dict[str, Any]:
    values["target"] = extract_wecom_key(values["target"])
    values["created_by_id"] = operator_id
    async with conn.transaction():
        row = await alerts_repo.insert_sender(conn, values)
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "alert_sender.create",
                "resource_type": "alert_sender",
                "resource_id": row["id"],
                "after_data": sanitize_snapshot(row),
                "request_id": request_id,
            },
        )
    return row


async def list_senders(conn: AsyncConnection, *, page: int, size: int, keyword: str = "") -> list[dict[str, Any]]:
    return await alerts_repo.list_senders(conn, offset=(page - 1) * size, limit=size, keyword=keyword)


async def count_senders(conn: AsyncConnection, *, keyword: str = "") -> int:
    return await alerts_repo.count_senders(conn, keyword=keyword)


async def get_sender(conn: AsyncConnection, sender_id: str) -> dict[str, Any]:
    row = await alerts_repo.find_sender(conn, sender_id)
    if row is None:
        raise NotFound(f"预警对象 {sender_id} 不存在")
    return row


async def update_sender(
    conn: AsyncConnection,
    sender_id: str,
    *,
    version: int,
    changes: dict[str, Any],
    operator_id: str,
    request_id: str = "",
) -> dict[str, Any]:
    before = await get_sender(conn, sender_id)
    if "target" in changes and changes["target"]:
        changes["target"] = extract_wecom_key(changes["target"])
    async with conn.transaction():
        row = await alerts_repo.update_sender(conn, sender_id, version, changes, operator_id)
        if row is None:
            raise Conflict("版本冲突，请刷新后重试")
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "alert_sender.update",
                "resource_type": "alert_sender",
                "resource_id": sender_id,
                "before_data": sanitize_snapshot(before),
                "after_data": sanitize_snapshot(row),
                "request_id": request_id,
            },
        )
    return row


async def delete_sender(conn: AsyncConnection, sender_id: str, *, operator_id: str, request_id: str = "") -> None:
    before = await get_sender(conn, sender_id)
    used = await alerts_repo.count_rules_by_sender(conn, sender_id)
    if used:
        raise Conflict(f"该预警对象已被 {used} 条预警规则引用，请先修改规则再删除")
    async with conn.transaction():
        done = await alerts_repo.soft_delete_sender(conn, sender_id, operator_id)
        if not done:
            raise Conflict("预警对象不可删除")
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "alert_sender.delete",
                "resource_type": "alert_sender",
                "resource_id": sender_id,
                "before_data": sanitize_snapshot(before),
                "request_id": request_id,
            },
        )


async def test_send(
    conn: AsyncConnection, client: httpx.AsyncClient, sender_id: str, *, operator_name: str = ""
) -> dict[str, Any]:
    """测试发送：配完群 key 立即验证通道。留痕 alert_type=TEST_SEND。"""
    row = await get_sender(conn, sender_id)
    trigger = f"（{operator_name} 触发）" if operator_name else ""
    content = f"【AI 网关】预警通道测试消息{trigger}。收到即配置生效。"
    ok, response = await send_wecom_text(client, webhook_key=row["target"], content=content)
    await alerts_repo.insert_send_log(
        conn,
        {
            "sender_id": row["id"],
            "sender_name": row["name"],
            "channel_type": row["channel_type"],
            "alert_type": "TEST_SEND",
            "content": content,
            "status": "SUCCESS" if ok else "FAILED",
            "response": response,
        },
    )
    return {"ok": ok, "response": response}


# ---- 日志查询 ----


async def list_send_logs(
    conn: AsyncConnection, *, page: int, size: int, alert_type: str = "", status: str = ""
) -> list[dict[str, Any]]:
    return await alerts_repo.list_send_logs(
        conn, offset=(page - 1) * size, limit=size, alert_type=alert_type, status=status
    )


async def count_send_logs(conn: AsyncConnection, *, alert_type: str = "", status: str = "") -> int:
    return await alerts_repo.count_send_logs(conn, alert_type=alert_type, status=status)


# ---- 预警规则 ----

# 指标×维度兼容矩阵：次数类无渠道（拒绝在上游选择之前，日志无渠道身份）
COUNT_METRICS = {"LIMIT_HIT", "COST_LIMIT_HIT", "CIRCUIT_HIT", "ALERT_RULE_HIT"}
RATE_METRICS = {"UPSTREAM_ERROR_RATE", "UPSTREAM_TIMEOUT_RATE"}
METRIC_SCOPES: dict[str, set[str]] = {
    **{m: {"GLOBAL", "ALIAS", "SYSTEM"} for m in COUNT_METRICS},
    **{m: {"GLOBAL", "ALIAS", "CHANNEL", "SYSTEM"} for m in RATE_METRICS},
}
METRIC_LABELS = {
    "LIMIT_HIT": "限流命中",
    "COST_LIMIT_HIT": "费用超限",
    "CIRCUIT_HIT": "熔断命中",
    "UPSTREAM_ERROR_RATE": "上游失败率",
    "UPSTREAM_TIMEOUT_RATE": "上游超时率",
    "ALERT_RULE_HIT": "用量告警触达",
}
SCOPE_LABELS = {"GLOBAL": "全局", "ALIAS": "模型", "CHANNEL": "渠道", "SYSTEM": "系统"}


def validate_rule_values(values: dict[str, Any], *, partial: bool = False) -> None:
    """规则字段校验：兼容矩阵、率类阈值范围、对象必填。partial=True 时只校验出现的字段组合。"""
    metric = values.get("metric")
    scope = values.get("scope")
    if metric and scope and scope not in METRIC_SCOPES.get(metric, set()):
        raise ValidationFailed(
            fields={
                "scope": f"{METRIC_LABELS.get(metric, metric)}不支持{SCOPE_LABELS.get(scope, scope)}维度"
                "（次数类指标无渠道维度，率类全维度可选）"
            }
        )
    if metric in RATE_METRICS and "threshold" in values:
        threshold = float(values["threshold"])
        if not 0 < threshold <= 100:
            raise ValidationFailed(fields={"threshold": "率类指标阈值为 1-100 的百分数"})
    if "sender_ids" in values and not values["sender_ids"]:
        raise ValidationFailed(fields={"sender_ids": "预警对象至少选择一个"})
    if scope and scope != "GLOBAL" and not values.get("target") and not partial:
        raise ValidationFailed(fields={"target": f"{SCOPE_LABELS.get(scope, scope)}维度必须选择作用对象"})


async def create_rule(
    conn: AsyncConnection, *, values: dict[str, Any], operator_id: str, request_id: str = ""
) -> dict[str, Any]:
    validate_rule_values(values)
    # 对象必须全部存在且未删除
    for sender_id in values["sender_ids"]:
        if await alerts_repo.find_sender(conn, sender_id) is None:
            raise ValidationFailed(fields={"sender_ids": f"预警对象 {sender_id} 不存在或已删除"})
    values["created_by_id"] = operator_id
    async with conn.transaction():
        row = await alerts_repo.insert_rule(conn, values)
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "alert_rule.create",
                "resource_type": "alert_rule",
                "resource_id": row["id"],
                "after_data": sanitize_snapshot(row),
                "request_id": request_id,
            },
        )
    return row


async def list_rules(conn: AsyncConnection, *, page: int, size: int, keyword: str = "") -> list[dict[str, Any]]:
    return await alerts_repo.list_rules(conn, offset=(page - 1) * size, limit=size, keyword=keyword)


async def count_rules(conn: AsyncConnection, *, keyword: str = "") -> int:
    return await alerts_repo.count_rules(conn, keyword=keyword)


async def get_rule(conn: AsyncConnection, rule_id: str) -> dict[str, Any]:
    row = await alerts_repo.find_rule(conn, rule_id)
    if row is None:
        raise NotFound(f"预警规则 {rule_id} 不存在")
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
    # 合并后校验（编辑可能只改部分字段）
    merged = {**before, **{k: v for k, v in changes.items() if v is not None or k in ("remark", "target")}}
    validate_rule_values(merged)
    if "sender_ids" in changes and changes["sender_ids"]:
        for sender_id in changes["sender_ids"]:
            if await alerts_repo.find_sender(conn, sender_id) is None:
                raise ValidationFailed(fields={"sender_ids": f"预警对象 {sender_id} 不存在或已删除"})
    async with conn.transaction():
        row = await alerts_repo.update_rule(conn, rule_id, version, changes, operator_id)
        if row is None:
            raise Conflict("版本冲突，请刷新后重试")
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "alert_rule.update",
                "resource_type": "alert_rule",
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
        done = await alerts_repo.soft_delete_rule(conn, rule_id, operator_id)
        if not done:
            raise Conflict("预警规则不可删除")
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "alert_rule.delete",
                "resource_type": "alert_rule",
                "resource_id": rule_id,
                "before_data": sanitize_snapshot(before),
                "request_id": request_id,
            },
        )
