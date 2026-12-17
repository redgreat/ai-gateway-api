"""预警任务：Key 到期每日扫描 + 个人 Key 滥用占比统计。

- Key 到期：扫描 expires_at 落在阈值窗口内的 ACTIVE Key，向全部启用对象推送企微文本；
  同一 Key 每日去重（Redis 标记，TTL 26h 跨日漂移兜底）。
- 滥用占比：近 7 天个人 Key 调用中携带系统来源字段（ext 打标 personal_key_system）的占比，
  超阈值（sys_settings alert.personal_key_abuse_ratio）按 Key 逐条预警；同一 Key 每日去重。

结构：scan_* 为依赖注入核心（测试可直连），run_* 为任务外壳（装配真实池/Redis/HTTP）。
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

import redis.asyncio as aioredis

from app.config import get_settings
from app.services.alerts_service import send_alert

logger = logging.getLogger("aigw.worker.alerts")


def _fmt_dt(value: Any) -> str:
    return value.strftime("%Y-%m-%d") if value else "无限期"


async def scan_key_expiry(conn: Any, redis: Any, client: Any, *, key_prefix: str) -> dict[str, int]:
    """Key 到期扫描核心（依赖注入，任务外壳与测试共用）。"""
    result = {"scanned": 0, "notified": 0, "skipped_dedup": 0}
    # 阈值从 sys_settings 读（热调）
    cur = await conn.execute(
        "SELECT setting_value FROM sys_settings WHERE setting_key = %s AND deleted IS FALSE",
        ("alert.key_expiry_days",),
    )
    row = await cur.fetchone()
    days = int(row["setting_value"]) if row else 14

    cur = await conn.execute(
        """SELECT k.id, k.name, k.key_prefix, k.owner_type, k.expires_at, s.name AS staff_name
           FROM api_keys k
           LEFT JOIN staff s ON s.id = k.bound_staff_id
           WHERE k.deleted IS FALSE AND k.status = 'ACTIVE' AND k.expires_at IS NOT NULL
             AND k.expires_at <= now() + make_interval(days => %s)
             AND k.expires_at > now()
           ORDER BY k.expires_at""",
        (days,),
    )
    keys = list(await cur.fetchall())
    result["scanned"] = len(keys)
    if not keys:
        return result

    lines: list[str] = []
    for key in keys:
        dedup_key = f"{key_prefix}alert:keyexp:{key['id']}:{key['expires_at']:%Y%m%d}"
        marked = await redis.set(dedup_key, "1", nx=True, ex=26 * 3600)
        if not marked:
            result["skipped_dedup"] += 1
            continue
        owner = "个人·" + (key["staff_name"] or "?") if key["owner_type"] == "PERSONAL" else key["owner_type"]
        remain = key["expires_at"] - datetime.now(key["expires_at"].tzinfo)
        lines.append(
            f"· {key['name']}（{key['key_prefix']}…，{owner}）{_fmt_dt(key['expires_at'])} 到期，"
            f"剩余 {max(remain.days, 0)} 天"
        )
    if not lines:
        return result
    content = "【AI 网关】Key 到期提醒\n以下 Key 即将到期，请及时评估续期或更换：\n" + "\n".join(lines)
    async with conn.transaction():
        sent = await send_alert(conn, client, alert_type="KEY_EXPIRY", content=content)
    result["notified"] = sent
    return result


async def run_key_expiry_scan() -> dict[str, int]:
    """Key 到期提醒：每日一次。"""
    from lunz.db.pool import create_pool
    from lunz.http import create_client

    settings = get_settings()
    pool = create_pool(settings.database.dsn, min_size=1, max_size=2)
    redis = aioredis.from_url(settings.redis.url, decode_responses=True)
    client = create_client()
    try:
        async with pool.connection() as conn:
            return await scan_key_expiry(conn, redis, client, key_prefix=settings.redis.key_prefix)
    finally:
        await client.aclose()
        await redis.aclose()
        await pool.close()


async def scan_personal_key_abuse(conn: Any, redis: Any, client: Any, *, key_prefix: str) -> dict[str, Any]:
    """个人 Key 滥用占比核心：近 7 天携带系统来源字段的调用占比超阈值 → 逐 Key 预警。"""
    result: dict[str, Any] = {"keys": 0, "notified": 0}
    cur = await conn.execute(
        "SELECT setting_value FROM sys_settings WHERE setting_key = %s AND deleted IS FALSE",
        ("alert.personal_key_abuse_ratio",),
    )
    row = await cur.fetchone()
    ratio_threshold = float(row["setting_value"]) if row else 0.2

    # 近 7 天按 Key 聚合：总调用 vs 滥用（ext 打标 personal_key_system）
    cur = await conn.execute(
        """SELECT l.api_key_id, k.name, k.key_prefix, s.name AS staff_name,
                  count(*) AS total,
                  count(*) FILTER (WHERE l.ext ? 'personal_key_system') AS abuse
           FROM model_call_logs l
           JOIN api_keys k ON k.id = l.api_key_id AND k.deleted IS FALSE
           LEFT JOIN staff s ON s.id = k.bound_staff_id
           WHERE k.owner_type = 'PERSONAL'
             AND l.created_at >= now() - interval '7 days'
           GROUP BY l.api_key_id, k.name, k.key_prefix, s.name
           HAVING count(*) >= 20
           ORDER BY abuse DESC""",
    )
    rows = list(await cur.fetchall())
    result["keys"] = len(rows)
    lines: list[str] = []
    for row in rows:
        if row["total"] == 0:
            continue
        ratio = row["abuse"] / row["total"]
        if ratio < ratio_threshold:
            continue
        dedup_key = f"{key_prefix}alert:abuse:{row['api_key_id']}"
        marked = await redis.set(dedup_key, "1", nx=True, ex=26 * 3600)
        if not marked:
            continue
        lines.append(
            f"· {row['name']}（{row['key_prefix']}…，{row['staff_name'] or '?'}）"
            f"近 7 天携带系统字段占比 {ratio:.0%}（{row['abuse']}/{row['total']}），阈值 {ratio_threshold:.0%}"
        )
    if not lines:
        return result
    content = (
        "【AI 网关】个人 Key 滥用预警\n"
        "以下个人 Key 频繁携带系统来源字段（疑似被接入系统侧链路，违背个人 Key 用途）：\n"
        + "\n".join(lines)
        + "\n请核实并纠正使用方式。"
    )
    async with conn.transaction():
        sent = await send_alert(conn, client, alert_type="PERSONAL_KEY_ABUSE", content=content)
    result["notified"] = sent
    return result


async def run_personal_key_abuse_scan() -> dict[str, Any]:
    """个人 Key 滥用占比扫描：每日一次。"""
    from lunz.db.pool import create_pool
    from lunz.http import create_client

    settings = get_settings()
    pool = create_pool(settings.database.dsn, min_size=1, max_size=2)
    redis = aioredis.from_url(settings.redis.url, decode_responses=True)
    client = create_client()
    try:
        async with pool.connection() as conn:
            return await scan_personal_key_abuse(conn, redis, client, key_prefix=settings.redis.key_prefix)
    finally:
        await client.aclose()
        await redis.aclose()
        await pool.close()


# ---- 预警规则评估（每分钟）----

from app.services.alerts_service import METRIC_LABELS, SCOPE_LABELS  # noqa: E402

_RATE_MIN_SAMPLE = 20  # 率类指标最小样本量：防小窗口小流量抖动误报


def _scope_filter(rule: dict[str, Any]) -> tuple[str, list[Any]]:
    """规则维度 → SQL 过滤片段。GLOBAL 无过滤。"""
    scope = rule["scope"]
    target = rule["target"]
    if scope == "ALIAS":
        return "AND alias = %s", [target]
    if scope == "CHANNEL":
        return "AND channel_id = %s", [target]
    if scope == "SYSTEM":
        return "AND system_code = %s", [target]
    return "", []


async def compute_metric(conn: Any, rule: dict[str, Any]) -> tuple[float, int]:
    """计算规则指标当前值。返回 (指标值, 样本量)。次数类样本量=命中数本身。"""
    where, params = _scope_filter(rule)
    window_sql = "created_at >= now() - make_interval(mins => %s)"
    args: list[Any] = [rule["window_minutes"], *params]
    metric = rule["metric"]

    if metric in ("LIMIT_HIT", "COST_LIMIT_HIT", "CIRCUIT_HIT", "ALERT_RULE_HIT"):
        if metric == "LIMIT_HIT":
            cond = "error_code = 'RATE_LIMITED' AND (ext->>'limit_metric') IS DISTINCT FROM 'COST'"
        elif metric == "COST_LIMIT_HIT":
            cond = "error_code = 'RATE_LIMITED' AND ext->>'limit_metric' = 'COST'"
        elif metric == "CIRCUIT_HIT":
            cond = "error_code = 'MODEL_CIRCUIT_OPEN'"
        else:
            cond = "ext ? 'limit_alert'"
        cur = await conn.execute(
            f"SELECT count(*) AS hits FROM model_call_logs WHERE {window_sql} AND {cond} {where}",
            args,
        )
        hits = int((await cur.fetchone())["hits"])
        return float(hits), hits

    # 率类：分子/分母。分母=到达上游的终态调用（拒绝类不计——根本没碰到上游）
    denom_cond = "status IN ('SUCCESS', 'UPSTREAM_ERROR', 'GATEWAY_ERROR', 'CLIENT_ABORTED')"
    if metric == "UPSTREAM_ERROR_RATE":
        numer_cond = "status = 'UPSTREAM_ERROR'"
    else:
        numer_cond = "status = 'UPSTREAM_ERROR' AND error_code = 'timeout'"
    cur = await conn.execute(
        f"""SELECT count(*) FILTER (WHERE {numer_cond}) AS numer, count(*) AS denom
            FROM model_call_logs WHERE {window_sql} AND {denom_cond} {where}""",
        args,
    )
    row = await cur.fetchone()
    numer, denom = int(row["numer"]), int(row["denom"])
    ratio = (numer / denom * 100) if denom else 0.0
    return ratio, denom


def format_rule_alert(rule: dict[str, Any], value: float, sample: int) -> str:
    """规则预警文本。"""
    metric = rule["metric"]
    unit = "%" if metric in ("UPSTREAM_ERROR_RATE", "UPSTREAM_TIMEOUT_RATE") else " 次"
    scope_text = SCOPE_LABELS[rule["scope"]]
    if rule["scope"] != "GLOBAL" and rule["target"]:
        scope_text = f"{scope_text}·{rule['target']}"
    threshold = float(rule["threshold"])
    threshold_text = f"{threshold:g}{unit}"
    actual_text = f"{value:.1f}{unit}" if unit == "%" else f"{int(value)}{unit}"
    lines = [
        f"【AI 网关】规则预警：{rule['name']}",
        f"指标：{METRIC_LABELS[metric]}（{scope_text}）",
        f"条件：{rule['window_minutes']} 分钟 ≥{threshold_text}，实测 {actual_text}（样本 {sample}）",
        f"处置：冷却 {rule['cooldown_minutes']} 分钟内不再重复提醒；请到调用日志与系统监控排查。",
    ]
    return "\n".join(lines)


async def scan_rules(conn: Any, redis: Any, client: Any, *, key_prefix: str) -> dict[str, int]:
    """规则评估核心（依赖注入）：每分钟一轮。

    启用规则逐条：计算指标 → 阈值比较（率类样本 <20 跳过）→ 冷却检查（Redis nx）→
    向规则绑定对象（停用对象跳过）逐一推送并留痕 alert_type=RULE_ALERT。
    """
    from app.repositories import alerts_repo
    from app.services.alerts_service import send_alert

    result = {"rules": 0, "triggered": 0, "sent": 0, "cooldown_skip": 0, "sample_skip": 0}
    rules = await alerts_repo.list_enabled_rules(conn)
    result["rules"] = len(rules)
    for rule in rules:
        value, sample = await compute_metric(conn, rule)
        is_rate = rule["metric"] in ("UPSTREAM_ERROR_RATE", "UPSTREAM_TIMEOUT_RATE")
        if is_rate and sample < _RATE_MIN_SAMPLE:
            result["sample_skip"] += 1
            continue
        if value < float(rule["threshold"]):
            continue
        result["triggered"] += 1
        dedup_key = f"{key_prefix}alert:rule:{rule['id']}"
        marked = await redis.set(dedup_key, "1", nx=True, ex=int(rule["cooldown_minutes"]) * 60)
        if not marked:
            result["cooldown_skip"] += 1
            continue
        # 定向推送：仅规则绑定且启用中的对象
        senders = []
        for sender_id in rule["sender_ids"]:
            sender = await alerts_repo.find_sender(conn, sender_id)
            if sender and sender["is_enabled"]:
                senders.append(sender)
        if not senders:
            logger.warning("规则 %s 命中但无可用预警对象（全部停用或删除）", rule["name"])
            continue
        content = format_rule_alert(rule, value, sample)
        async with conn.transaction():
            for sender in senders:
                result["sent"] += await send_alert(
                    conn, client, alert_type="RULE_ALERT", content=content, sender=sender
                )
    return result


async def run_evaluate_rules() -> dict[str, int]:
    """规则评估外壳：每分钟一次。"""
    from lunz.db.pool import create_pool
    from lunz.http import create_client

    settings = get_settings()
    pool = create_pool(settings.database.dsn, min_size=1, max_size=2)
    redis = aioredis.from_url(settings.redis.url, decode_responses=True)
    client = create_client()
    try:
        async with pool.connection() as conn, conn.transaction():
            return await scan_rules(conn, redis, client, key_prefix=settings.redis.key_prefix)
    finally:
        await client.aclose()
        await redis.aclose()
        await pool.close()
