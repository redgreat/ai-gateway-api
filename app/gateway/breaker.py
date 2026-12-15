"""熔断器：按 (channel_model_id) 维度，Redis 计数，失败率超阈值打开。

状态机：CLOSED -> OPEN（失败计数达阈值）-> 半开（open_seconds 后允许试探）-> CLOSED。
简化实现：OPEN 期间直接拒绝；open_seconds 后放行一个试探请求，成功则关闭。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any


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

    async def is_available(self, target: str) -> bool:
        """目标是否可用。OPEN 未到期不可用；到期后允许一个试探。"""
        open_until = await self.redis.get(self._open_key(target))
        if open_until is None:
            return True
        if float(open_until) > time.time():
            return False
        # 到期：尝试拿试探权（只有一个请求能拿到）
        got = await self.redis.set(self._probe_key(target), "1", nx=True, ex=max(1, self.config.open_seconds))
        return bool(got)

    async def record_success(self, target: str) -> None:
        await self.redis.delete(self._fail_key(target), self._open_key(target), self._probe_key(target))

    async def record_failure(self, target: str) -> None:
        """失败计数 +1；达到阈值打开熔断。试探期失败直接重开一个周期。"""
        # 半开试探失败：上游仍不可用，立即重开——否则 OPEN 到期后每个请求都变试探，放大击穿
        if await self.redis.get(self._probe_key(target)):
            await self.record_probe_failure(target)
            return
        fail_key = self._fail_key(target)
        count = await self.redis.incr(fail_key)
        if count == 1:
            await self.redis.expire(fail_key, self.config.window_seconds)
        if count >= self.config.failure_threshold:
            open_until = time.time() + self.config.open_seconds
            await self.redis.set(self._open_key(target), str(open_until), ex=max(1, self.config.open_seconds + 5))
            await self.redis.delete(fail_key, self._probe_key(target))

    async def record_probe_failure(self, target: str) -> None:
        """试探失败：重新打开一个周期。"""
        open_until = time.time() + self.config.open_seconds
        await self.redis.set(self._open_key(target), str(open_until), ex=max(1, self.config.open_seconds + 5))
        await self.redis.delete(self._probe_key(target))
