"""限额判定：Redis Lua 滑动窗口（分钟级）与固定窗口（北京自然日/月）。

- MINUTE/HOUR 用滑动窗口（zset 时间戳）；
- DAY/MONTH 用固定窗口计数器，key 含北京日期 / 月份，到期自动过期；
- 预扣模式：请求准入时 +1 请求数；token 在响应后补记；
- 任一规则超限即拒绝，reject_layer 取命中层级。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from lunz.core import timeutil

from app.domain.rules import exceeds_limit

# 滑动窗口计数：返回当前窗口内计数（含本次 incr 前）
SLIDING_LUA = """
local key = KEYS[1]
local now_ms = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local increment = tonumber(ARGV[3])
redis.call('ZREMRANGEBYSCORE', key, 0, now_ms - window_ms)
local current = redis.call('ZCARD', key)
if increment > 0 then
    redis.call('ZADD', key, now_ms, now_ms .. ':' .. math.random(1000000))
    redis.call('PEXPIRE', key, window_ms)
end
return current
"""

# 批量准入原子判定（技术文档 §5.6：单 Lua「检查 → 全部通过才累加」，避免部分扣减）：
# KEYS 为各规则计数器 key；ARGV[1]=now_ms，ARGV[2]=模式，其后每规则四元组 wtype('s'/'f'), wsize, threshold, cost
# 滑动窗 wsize=window_ms；固定窗 wsize=ttl_seconds。返回超限序号与扣减前用量的二元组数组；告警模式始终累加全部规则
ADMIT_BATCH_LUA = """
local now_ms = tonumber(ARGV[1])
local n = #KEYS
local alert = ARGV[2] == "alert"
local hits = {}
for i = 1, n do
    local base = (i - 1) * 4 + 3
    local wtype = ARGV[base]
    local wsize = tonumber(ARGV[base + 1])
    local threshold = tonumber(ARGV[base + 2])
    local current
    if wtype == 's' then
        redis.call('ZREMRANGEBYSCORE', KEYS[i], 0, now_ms - wsize)
        current = redis.call('ZCARD', KEYS[i])
    else
        current = tonumber(redis.call('GET', KEYS[i]) or '0')
    end
    if current >= threshold then
        if not alert then return {{i, current}} end
        table.insert(hits, {i, current})
    end
end
for i = 1, n do
    local base = (i - 1) * 4 + 3
    local wtype = ARGV[base]
    local wsize = tonumber(ARGV[base + 1])
    local cost = tonumber(ARGV[base + 3])
    if wtype == 's' then
        redis.call('ZADD', KEYS[i], now_ms, now_ms .. ':' .. i .. ':' .. math.random(1000000))
        redis.call('PEXPIRE', KEYS[i], wsize)
    else
        if cost > 0 then
            redis.call('INCRBY', KEYS[i], cost)
            redis.call('EXPIRE', KEYS[i], wsize)
        end
    end
end
return hits
"""

# 固定窗口计数（INCRBYFLOAT：请求数为整、成本为小数，两者兼容；限流是治理口径非记账，浮点精度可接受）
FIXED_LUA = """
local key = KEYS[1]
local ttl_seconds = tonumber(ARGV[1])
local increment = tonumber(ARGV[2])
local current = tonumber(redis.call('GET', key) or '0')
if increment > 0 then
    local marker = nil
    if ARGV[3] and ARGV[3] ~= '' then
        marker = key .. ':settled:' .. ARGV[3]
        if redis.call('EXISTS', marker) == 1 then return tostring(current) end
    end
    current = tonumber(redis.call('INCRBYFLOAT', key, increment))
    if marker then redis.call('SET', marker, '1', 'EX', ttl_seconds) end
    redis.call('EXPIRE', key, ttl_seconds)
end
return tostring(current)
"""


@dataclass
class CompiledRule:
    layer: str
    target_key: str
    metric: str
    window_unit: str
    threshold: float
    action: str
    redis_key: str = ""
    window_ms: int = 0
    ttl_seconds: int = 0


def window_key_parts(window_unit: str, now: float | None = None) -> tuple[str, int]:
    """固定窗口的 key 后缀与 TTL（秒）。北京时间的日 / 月。"""
    instant = time.time() if now is None else now
    local = timeutil.to_shanghai(datetime.fromtimestamp(instant, UTC))
    start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    if window_unit == "DAY":
        return local.strftime("%Y%m%d"), int(start.timestamp() + 86400 - instant) + 60
    if window_unit == "MONTH":
        end = start.replace(year=start.year + start.month // 12, month=start.month % 12 + 1, day=1)
        return local.strftime("%Y%m"), int(end.timestamp() - instant) + 60
    raise ValueError(f"{window_unit} 不是固定窗口")


def compile_rule(rule: dict[str, Any], *, prefix: str = "aigw:rl:", now: float | None = None) -> CompiledRule:
    window_unit = rule["window_unit"]
    metric = rule["metric"]
    base = f"{prefix}{rule['target_key']}:{metric}:{window_unit}"
    compiled = CompiledRule(
        layer=rule["layer"],
        target_key=rule["target_key"],
        metric=metric,
        window_unit=window_unit,
        threshold=float(rule["threshold"]),
        action=rule["action"],
    )
    if window_unit == "MINUTE":
        compiled.window_ms = 60_000
        compiled.redis_key = base + ":sliding"
    elif window_unit == "HOUR":
        compiled.window_ms = 3_600_000
        compiled.redis_key = base + ":sliding"
    else:
        suffix, ttl = window_key_parts(window_unit, now)
        compiled.redis_key = f"{base}:{suffix}"
        compiled.ttl_seconds = ttl
    return compiled


class RateLimiter:
    """Redis 限额执行器。"""

    def __init__(self, redis_client: Any, *, prefix: str = "aigw:rl:") -> None:
        self.redis = redis_client
        self.prefix = prefix

    async def check_and_consume(
        self,
        rules: list[dict[str, Any]],
        *,
        cost: int = 1,
        metric_filter: tuple[str, ...] = ("RPM", "REQUESTS"),
    ) -> tuple[bool, dict[str, Any] | None]:
        """准入判定：只计请求数类指标；单 Lua 原子「全检查→全通过才扣减」，杜绝部分扣减。"""
        hits = await self._count_requests(rules, metric_filter, cost, alert=False)
        return (False, hits[0]) if hits else (True, None)

    async def _count_requests(
        self, rules: list[dict[str, Any]], metric_filter: tuple[str, ...], cost: int, *, alert: bool
    ) -> list[dict[str, Any]]:
        applicable = [raw for raw in rules if raw["metric"] in metric_filter]
        if not applicable:
            return []
        compiled = [compile_rule(raw, prefix=self.prefix) for raw in applicable]
        keys: list[str] = []
        argv: list[Any] = [int(time.time() * 1000), "alert" if alert else "enforce"]
        for rule in compiled:
            keys.append(rule.redis_key)
            if rule.window_unit in ("MINUTE", "HOUR"):
                argv += ["s", rule.window_ms, rule.threshold, cost]
            else:
                argv += ["f", rule.ttl_seconds, rule.threshold, cost]
        hits = await self.redis.eval(ADMIT_BATCH_LUA, len(keys), *keys, *argv)
        return [{**applicable[int(index) - 1], "usage": int(current)} for index, current in hits]

    async def alert_hits(self, rules: list[dict[str, Any]]) -> list[dict[str, Any]]:
        hits = await self._count_requests(rules, ("RPM", "REQUESTS"), 1, alert=True)
        for rule in rules:
            if rule["metric"] in ("TPM", "TOKENS", "COST"):
                current = await self.read_usage(rule)
                if exceeds_limit(current, float(rule["threshold"])):
                    hits.append({**rule, "usage": current})
        return hits

    async def record_post_usage(
        self,
        rules: list[dict[str, Any]],
        *,
        tokens: int = 0,
        cost: float = 0.0,
        event_id: str = "",
        occurred_at: float | None = None,
    ) -> None:
        """响应后补记后置类指标：TPM/TOKENS 计 token 数，COST 计成本金额（费用在请求结束后累加，req6）。"""
        if tokens <= 0 and cost <= 0:
            return
        now = time.time()
        instant = occurred_at if occurred_at is not None else now
        now_ms = int(instant * 1000)
        for raw in rules:
            metric = raw["metric"]
            if metric in ("TPM", "TOKENS"):
                amount: float = float(tokens)
            elif metric == "COST":
                amount = cost
            else:
                continue
            if amount <= 0:
                continue
            rule = compile_rule(raw, prefix=self.prefix, now=instant)
            if rule.window_ms:
                if int(now * 1000) - now_ms >= rule.window_ms:
                    continue
                if metric == "COST":
                    await self.redis.eval(
                        TOKEN_SLIDING_LUA, 1, rule.redis_key, now_ms, rule.window_ms, amount, event_id
                    )
                else:
                    await self._token_window(rule, int(now * 1000), tokens, now_ms, event_id)
            else:
                ttl = rule.ttl_seconds - int(now - instant)
                if (
                    ttl <= 0
                    or window_key_parts(rule.window_unit, now)[0] != window_key_parts(rule.window_unit, instant)[0]
                ):
                    continue
                await self.redis.eval(FIXED_LUA, 1, rule.redis_key, ttl, amount, event_id)

    # 兼容旧名（invoke 已迁移后无引用即可删）
    async def record_tokens(self, rules: list[dict[str, Any]], tokens: int) -> None:
        await self.record_post_usage(rules, tokens=tokens)

    async def usage_exceeded(
        self, rules: list[dict[str, Any]], *, metrics: tuple[str, ...], est: float = 0
    ) -> tuple[bool, dict[str, Any] | None]:
        """准入预检：当前用量 + 估算 > 阈值则拒。COST 按设计不带估算（est=0，达到阈值后下一个请求被拒）。"""
        for raw in rules:
            if raw["metric"] not in metrics:
                continue
            current = await self.read_usage(raw)
            # est>0：估算后超阈值才拒（恰好用满放行）；est=0（COST）：达到阈值即拒下一个请求（req6）
            threshold = float(raw["threshold"])
            if exceeds_limit(current, threshold, est):
                return True, {**raw, "usage": current}
        return False, None

    async def token_usage_exceeded(
        self, rules: list[dict[str, Any]], *, est_tokens: int = 0
    ) -> tuple[bool, dict[str, Any] | None]:
        """准入时的 token 类预检：当前用量 + 估算 > 阈值则拒。"""
        return await self.usage_exceeded(rules, metrics=("TPM", "TOKENS"), est=est_tokens)

    async def _token_window(
        self, rule: CompiledRule, now_ms: int, tokens: int = 0, occurred_ms: int = 0, event_id: str = ""
    ) -> float:
        key = rule.redis_key
        value = await self.redis.eval(
            TOKEN_WINDOW_LUA, 2, key, f"{{{key}}}:tokens", now_ms, rule.window_ms, tokens, occurred_ms, event_id
        )
        return float(value)

    async def read_usage(self, raw: dict[str, Any]) -> float:
        """单规则当前窗口用量读取（试算 / 规则列表当前用量展示）。"""
        rule = compile_rule(raw, prefix=self.prefix)
        if rule.window_unit in ("MINUTE", "HOUR"):
            if rule.metric in ("TPM", "TOKENS"):
                return await self._token_window(rule, int(time.time() * 1000))
            if rule.metric == "COST":
                value = await self.redis.eval(TOKEN_SUM_LUA, 1, rule.redis_key, int(time.time() * 1000), rule.window_ms)
                return float(value or 0)
            # RPM/REQUESTS 滑动窗：成员固定 1 次一个，ZCARD 即计数
            now_ms = int(time.time() * 1000)
            await self.redis.zremrangebyscore(rule.redis_key, 0, now_ms - rule.window_ms)
            return float(await self.redis.zcard(rule.redis_key))
        value = await self.redis.eval(FIXED_LUA, 1, rule.redis_key, rule.ttl_seconds, 0)
        return float(value or 0)


# 保留原有 zset 供滚动升级和重建。附加缓存只用于整数 Token，避免费用反复加减的浮点误差。
# 旧节点会裁掉过期前缀并追加成员，故同时比对数量和首成员，识别数量不变的替换。
TOKEN_WINDOW_LUA = """
local key, cache = KEYS[1], KEYS[2]
local now, window, amount = tonumber(ARGV[1]), tonumber(ARGV[2]), tonumber(ARGV[3])
local cutoff = now - window
local size = redis.call('ZCARD', key)
local count, total, first = string.match(redis.call('GET', cache) or '', '^(%d+):(%d+):(.+)$')
local valid = size > 0 and tonumber(count) == size and first == redis.call('ZRANGE', key, 0, 0)[1]
local function sum(rows)
    local value = 0
    for _, member in ipairs(rows) do
        value = value + (tonumber(string.match(member, '^([^:]+):')) or 0)
    end
    return value
end
local expired = redis.call('ZCOUNT', key, '-inf', cutoff)
if valid and expired == 0 and amount == 0 then return total end
if valid and expired < size / 2 then
    total = tonumber(total)
    if expired > 0 then
        total = total - sum(redis.call('ZRANGEBYSCORE', key, '-inf', cutoff))
        redis.call('ZREMRANGEBYSCORE', key, '-inf', cutoff)
    end
else
    if expired > 0 then redis.call('ZREMRANGEBYSCORE', key, '-inf', cutoff) end
    total = sum(redis.call('ZRANGE', key, 0, -1))
end
if amount > 0 and tonumber(ARGV[4]) > cutoff then
    local id = ARGV[5]
    if id == '' then id = ARGV[4] .. ':' .. math.random(1000000) end
    local added = redis.call('ZADD', key, 'NX', ARGV[4], ARGV[3] .. ':' .. id)
    total = total + added * amount
    redis.call('PEXPIRE', key, window)
end
size = redis.call('ZCARD', key)
if size > 0 then
    first = redis.call('ZRANGE', key, 0, 0)[1]
    redis.call('SET', cache, size .. ':' .. total .. ':' .. first, 'PX', window)
else
    redis.call('DEL', cache)
end
return tostring(total)
"""

# 费用滑动窗口沿用逐项求和。
TOKEN_SLIDING_LUA = """
local key = KEYS[1]
local now_ms = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local tokens = tonumber(ARGV[3])
redis.call('ZREMRANGEBYSCORE', key, 0, now_ms - window_ms)
if tokens > 0 then
    local member = ARGV[4]
    if not member or member == '' then member = now_ms .. ':' .. math.random(1000000) end
    redis.call('ZADD', key, 'NX', now_ms, tokens .. ':' .. member)
    redis.call('PEXPIRE', key, window_ms)
end
return 0
"""

TOKEN_SUM_LUA = """
local key = KEYS[1]
local now_ms = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
redis.call('ZREMRANGEBYSCORE', key, 0, now_ms - window_ms)
local members = redis.call('ZRANGE', key, 0, -1)
local sum = 0
for i, member in ipairs(members) do
    local count = tonumber(string.match(member, '^([^:]+):'))
    if count then sum = sum + count end
end
return tostring(sum)
"""
