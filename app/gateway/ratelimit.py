"""限额判定：Redis Lua 滑动窗口（分钟级）与固定窗口（北京自然日/月）。

- MINUTE/HOUR 用滑动窗口（zset 时间戳）；
- DAY/MONTH 用固定窗口计数器，key 含北京日期 / 月份，到期自动过期；
- 预扣模式：请求准入时 +1 请求数；token 在响应后补记；
- 任一规则超限即拒绝，reject_layer 取命中层级。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from lunz.core import timeutil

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
# KEYS 为各规则计数器 key；ARGV[1]=now_ms，其后每规则四元组 wtype('s'/'f'), wsize, threshold, cost
# 滑动窗 wsize=window_ms；固定窗 wsize=ttl_seconds。返回 0=全部通过且已扣减；>0=超限规则的序号(1-based)
ADMIT_BATCH_LUA = """
local now_ms = tonumber(ARGV[1])
local n = #KEYS
for i = 1, n do
    local base = (i - 1) * 4 + 2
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
        return i
    end
end
for i = 1, n do
    local base = (i - 1) * 4 + 2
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
return 0
"""

# 固定窗口计数（INCRBYFLOAT：请求数为整、成本为小数，两者兼容；限流是治理口径非记账，浮点精度可接受）
FIXED_LUA = """
local key = KEYS[1]
local ttl_seconds = tonumber(ARGV[1])
local increment = tonumber(ARGV[2])
local current = tonumber(redis.call('GET', key) or '0')
if increment > 0 then
    current = tonumber(redis.call('INCRBYFLOAT', key, increment))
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
    local = timeutil.to_shanghai(timeutil.utcnow())
    if window_unit == "DAY":
        start = timeutil.shanghai_day_start()
        end = start.timestamp() + 86400
        return local.strftime("%Y%m%d"), int(end - time.time()) + 60
    if window_unit == "MONTH":
        start = timeutil.shanghai_month_start()
        if start.month == 12:
            end_local = start.replace(year=start.year + 1, month=1)
        else:
            end_local = start.replace(month=start.month + 1)
        ttl = int(end_local.timestamp() - time.time()) + 60
        return local.strftime("%Y%m"), ttl
    raise ValueError(f"{window_unit} 不是固定窗口")


def compile_rule(rule: dict[str, Any], *, prefix: str = "aigw:rl:") -> CompiledRule:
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
        suffix, ttl = window_key_parts(window_unit)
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
        applicable = [raw for raw in rules if raw["metric"] in metric_filter]
        if not applicable:
            return True, None
        compiled = [compile_rule(raw, prefix=self.prefix) for raw in applicable]
        keys: list[str] = []
        argv: list[Any] = [int(time.time() * 1000)]
        for rule in compiled:
            keys.append(rule.redis_key)
            if rule.window_unit in ("MINUTE", "HOUR"):
                argv += ["s", rule.window_ms, rule.threshold, cost]
            else:
                argv += ["f", rule.ttl_seconds, rule.threshold, cost]
        hit_index = int(await self.redis.eval(ADMIT_BATCH_LUA, len(keys), *keys, *argv) or 0)
        if hit_index > 0:
            return False, applicable[hit_index - 1]
        return True, None

    async def record_post_usage(self, rules: list[dict[str, Any]], *, tokens: int = 0, cost: float = 0.0) -> None:
        """响应后补记后置类指标：TPM/TOKENS 计 token 数，COST 计成本金额（费用在请求结束后累加，req6）。"""
        if tokens <= 0 and cost <= 0:
            return
        now_ms = int(time.time() * 1000)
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
            rule = compile_rule(raw, prefix=self.prefix)
            # 滑动窗成员内嵌数值、固定窗 INCRBYFLOAT，均兼容整数与小数
            if rule.window_unit in ("MINUTE", "HOUR"):
                await self.redis.eval(TOKEN_SLIDING_LUA, 1, rule.redis_key, now_ms, rule.window_ms, amount)
            else:
                await self.redis.eval(FIXED_LUA, 1, rule.redis_key, rule.ttl_seconds, amount)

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
            if (est > 0 and current + est > threshold) or (est == 0 and current >= threshold):
                return True, raw
        return False, None

    async def token_usage_exceeded(
        self, rules: list[dict[str, Any]], *, est_tokens: int = 0
    ) -> tuple[bool, dict[str, Any] | None]:
        """准入时的 token 类预检：当前用量 + 估算 > 阈值则拒。"""
        return await self.usage_exceeded(rules, metrics=("TPM", "TOKENS"), est=est_tokens)

    async def read_usage(self, raw: dict[str, Any]) -> float:
        """单规则当前窗口用量读取（试算 / 规则列表当前用量展示）。"""
        rule = compile_rule(raw, prefix=self.prefix)
        if rule.window_unit in ("MINUTE", "HOUR"):
            if rule.metric in ("TPM", "TOKENS", "COST"):
                value = await self.redis.eval(TOKEN_SUM_LUA, 1, rule.redis_key, int(time.time() * 1000), rule.window_ms)
                return float(value or 0)
            # RPM/REQUESTS 滑动窗：成员固定 1 次一个，ZCARD 即计数
            now_ms = int(time.time() * 1000)
            await self.redis.zremrangebyscore(rule.redis_key, 0, now_ms - rule.window_ms)
            return float(await self.redis.zcard(rule.redis_key))
        value = await self.redis.eval(FIXED_LUA, 1, rule.redis_key, rule.ttl_seconds, 0)
        return float(value or 0)


# token 滑动窗口：成员值即 token 数，ZCARD 不适用，需要求和；用 hash+zset 双写太重，
# 简化为成员 score=时间戳、member 内嵌 token 数，求和用 Lua 遍历（窗口内数量级可控）
TOKEN_SLIDING_LUA = """
local key = KEYS[1]
local now_ms = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local tokens = tonumber(ARGV[3])
redis.call('ZREMRANGEBYSCORE', key, 0, now_ms - window_ms)
if tokens > 0 then
    redis.call('ZADD', key, now_ms, tokens .. ':' .. now_ms .. ':' .. math.random(1000000))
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
