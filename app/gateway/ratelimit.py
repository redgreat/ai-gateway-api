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

# 固定窗口计数
FIXED_LUA = """
local key = KEYS[1]
local ttl_seconds = tonumber(ARGV[1])
local increment = tonumber(ARGV[2])
local current = tonumber(redis.call('GET', key) or '0')
if increment > 0 then
    current = redis.call('INCRBY', key, increment)
    redis.call('EXPIRE', key, ttl_seconds)
end
return current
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
        """准入判定：只计请求数类指标。返回 (是否放行, 命中规则)。"""
        now_ms = int(time.time() * 1000)
        for raw in rules:
            if raw["metric"] not in metric_filter:
                continue
            rule = compile_rule(raw, prefix=self.prefix)
            if rule.window_unit in ("MINUTE", "HOUR"):
                current = await self.redis.eval(SLIDING_LUA, 1, rule.redis_key, now_ms, rule.window_ms, 0)
                if current >= rule.threshold:
                    return False, raw
                await self.redis.eval(SLIDING_LUA, 1, rule.redis_key, now_ms, rule.window_ms, cost)
            else:
                current = await self.redis.eval(FIXED_LUA, 1, rule.redis_key, rule.ttl_seconds, 0)
                if current >= rule.threshold:
                    return False, raw
                await self.redis.eval(FIXED_LUA, 1, rule.redis_key, rule.ttl_seconds, cost)
        return True, None

    async def record_tokens(self, rules: list[dict[str, Any]], tokens: int) -> None:
        """响应后补记 token 消耗（TPM/TOKENS）。"""
        if tokens <= 0:
            return
        now_ms = int(time.time() * 1000)
        for raw in rules:
            if raw["metric"] not in ("TPM", "TOKENS"):
                continue
            rule = compile_rule(raw, prefix=self.prefix)
            # token 记账：每次调用一个成员项，值为 token 数（滑动窗口）或incrby（固定窗口）
            if rule.window_unit in ("MINUTE", "HOUR"):
                await self.redis.eval(TOKEN_SLIDING_LUA, 1, rule.redis_key, now_ms, rule.window_ms, tokens)
            else:
                await self.redis.eval(FIXED_LUA, 1, rule.redis_key, rule.ttl_seconds, tokens)

    async def token_usage_exceeded(
        self, rules: list[dict[str, Any]], *, est_tokens: int = 0
    ) -> tuple[bool, dict[str, Any] | None]:
        """准入时的 token 类预检：当前用量 + 估算 > 阈值则拒。"""
        for raw in rules:
            if raw["metric"] not in ("TPM", "TOKENS"):
                continue
            rule = compile_rule(raw, prefix=self.prefix)
            if rule.window_unit in ("MINUTE", "HOUR"):
                current = await self.redis.eval(
                    TOKEN_SUM_LUA, 1, rule.redis_key, int(time.time() * 1000), rule.window_ms
                )
            else:
                current = int(await self.redis.eval(FIXED_LUA, 1, rule.redis_key, rule.ttl_seconds, 0) or 0)
            if current + est_tokens > rule.threshold:
                return True, raw
        return False, None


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
    local count = tonumber(string.match(member, '^(%d+):'))
    if count then sum = sum + count end
end
return sum
"""
