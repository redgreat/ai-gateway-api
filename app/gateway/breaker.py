"""熔断器：按 (channel_model_id) 维度，Redis 计数，失败率超阈值打开。

状态机：CLOSED -> OPEN（失败计数达阈值）-> 半开（open_seconds 后允许试探）-> CLOSED。
简化实现：OPEN 期间直接拒绝；open_seconds 后放行一个试探请求，成功则关闭。
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

# 每对键为 open、probe。先检查全部维度，再一起获取半开试探权。
_ACQUIRE = """
local probes = {}
for i = 1, #KEYS, 2 do
    if redis.call('EXISTS', KEYS[i+1]) == 1 then return 0 end
    local until_time = redis.call('GET', KEYS[i])
    if until_time then
        if tonumber(until_time) > tonumber(ARGV[1]) then return 0 end
        table.insert(probes, KEYS[i+1])
    end
end
for _, key in ipairs(probes) do
    redis.call('SET', key, ARGV[2], 'EX', ARGV[3])
end
return 1 + #probes
"""

_RELEASE = """
for _, key in ipairs(KEYS) do
    if redis.call('GET', key) == ARGV[1] then redis.call('DEL', key) end
end
"""


# 试探过期后旧请求可能才返回，只有当前持有者可以关闭或重开熔断。
_FEEDBACK = """
local function feedback(fails, opened, lease)
    local probe = redis.call('GET', lease)
    if probe and probe ~= ARGV[1] then return end
    if not probe and redis.call('EXISTS', opened) == 1 then return end
    if ARGV[2] == 'success' then
        redis.call('DEL', fails, opened, lease)
        return
    end
    if not probe then
        local count = redis.call('INCR', fails)
        if count == 1 then redis.call('EXPIRE', fails, ARGV[3]) end
        if count < tonumber(ARGV[4]) then return end
    end
    redis.call('SET', opened, ARGV[5], 'EX', ARGV[6])
    redis.call('DEL', fails, lease)
end
for i = 1, #KEYS, 3 do
    feedback(KEYS[i], KEYS[i+1], KEYS[i+2])
end
"""


@dataclass
class BreakerConfig:
    failure_threshold: int = 5
    window_seconds: int = 60
    open_seconds: int = 30


class CircuitBreaker:
    def __init__(self, redis_client: Any, config: BreakerConfig, *, prefix: str = "aigw:cb:") -> None:
        self.redis = redis_client
        self.config = config
        self.prefix = prefix

    def _fail_key(self, target: str) -> str:
        return f"{self.prefix}{target}:fails"

    def _open_key(self, target: str) -> str:
        return f"{self.prefix}{target}:open"

    def _probe_key(self, target: str) -> str:
        return f"{self.prefix}{target}:probe"

    async def available_targets(self, targets: list[str]) -> set[str]:
        """一次读取所有候选的熔断和试探状态。仅预筛，执行前仍原子抢占试探权。"""
        unique = list(dict.fromkeys(targets))
        if not unique:
            return set()
        keys = [key for target in unique for key in (self._open_key(target), self._probe_key(target))]
        states = await self.redis.mget(keys)
        now = time.time()
        return {
            target
            for target, until, probe in zip(unique, states[::2], states[1::2], strict=True)
            if probe is None and (until is None or float(until) <= now)
        }

    async def can_try(self, target: str) -> bool:
        return target in await self.available_targets([target])

    @asynccontextmanager
    async def attempt(self, targets: list[str]) -> AsyncIterator[str | None]:
        keys = [key for target in targets for key in (self._open_key(target), self._probe_key(target))]
        owner = uuid4().hex
        state = await self.redis.eval(_ACQUIRE, len(keys), *keys, time.time(), owner, max(1, self.config.open_seconds))
        try:
            yield owner if state else None
        finally:
            if state > 1:
                # 取消、参数错误等不应占用试探权，也不能释放其他请求的锁。
                probes = keys[1::2]
                await self.redis.eval(_RELEASE, len(probes), *probes, owner)

    async def is_available(self, target: str) -> bool:
        """目标是否可用。OPEN 未到期不可用；到期后允许一个试探。"""
        state = await self.redis.eval(
            _ACQUIRE,
            2,
            self._open_key(target),
            self._probe_key(target),
            time.time(),
            "1",
            max(1, self.config.open_seconds),
        )
        return bool(state)

    async def feedback(self, targets: list[str], owner: str, *, success: bool) -> None:
        """渠道、渠道模型共用一次往返，各自校验试探权和失败阈值。"""
        if not targets:
            return
        keys = [
            key
            for target in targets
            for key in (self._fail_key(target), self._open_key(target), self._probe_key(target))
        ]
        outcome = "success" if success else "failure"
        await self.redis.eval(
            _FEEDBACK,
            len(keys),
            *keys,
            owner,
            outcome,
            self.config.window_seconds,
            self.config.failure_threshold,
            time.time() + self.config.open_seconds,
            max(1, self.config.open_seconds + 5),
        )

    async def record_success(self, target: str, owner: str = "1") -> None:
        await self.feedback([target], owner, success=True)

    async def record_failure(self, target: str, owner: str = "1") -> None:
        await self.feedback([target], owner, success=False)
