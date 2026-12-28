"""按 Redis 命名空间汇总近期上报的网关进程，不在调用热路径上访问 Redis。"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from contextlib import suppress
from typing import Any
from uuid import uuid4

from app.runtime.snapshot import SnapshotReloader, SnapshotStore

logger = logging.getLogger("aigw.snapshot")
INTERVAL = 10
TTL = 35

# 单键原子更新；使用 Redis 时钟避免节点时钟偏差。无存活进程时整键自动过期。
_REPORT = """
local now = tonumber(redis.call('TIME')[1])
local ttl = tonumber(ARGV[3])
redis.call('HSET', KEYS[1], ARGV[1], now .. ':' .. ARGV[2])
redis.call('EXPIRE', KEYS[1], ttl)
local entries = redis.call('HGETALL', KEYS[1])
local versions = {}
for i = 1, #entries, 2 do
    local ts, version = string.match(entries[i+1], '^(%d+):(%x+)$')
    if not ts or tonumber(ts) <= now - ttl then
        redis.call('HDEL', KEYS[1], entries[i])
    elseif entries[i] ~= ARGV[1] then
        table.insert(versions, version)
    end
end
return versions
"""


class SnapshotPeers:
    def __init__(self, store: SnapshotStore, redis: Any, prefix: str, reloader: SnapshotReloader) -> None:
        self.store = store
        self.reloader = reloader
        self.redis = redis
        self.key = prefix + "snapshot:peers"
        self.instance = uuid4().hex
        self._task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()

    async def report(self) -> dict[str, int] | None:
        """只返回版本分布。Redis 超时或本次查询中途切版时不报告一致。"""
        try:
            async with asyncio.timeout(2), self._lock:
                view = self.store.current
                others = await self.redis.eval(_REPORT, 1, self.key, self.instance, view.version, TTL)
                if self.store.current is not view:
                    return None
                counts = Counter([view.version])
                counts.update(v.decode() if isinstance(v, bytes) else v for v in others)
                return dict(counts)
        except Exception:
            logger.warning("快照版本心跳不可用")
            return None

    async def _run(self) -> None:
        divergent = 0
        while True:
            self.store.changed.clear()
            versions = await self.report()
            if versions is not None:
                divergent = divergent + 1 if len(versions) > 1 else 0
                # 两轮仍不一致才从数据库补读，持续分歧交由正常轮询，避免反复触发。
                if divergent == 2:
                    await self.reloader.load_once()
            with suppress(TimeoutError):
                await asyncio.wait_for(self.store.changed.wait(), timeout=INTERVAL)

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="snapshot-peers")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        try:
            async with asyncio.timeout(2):
                await self.redis.hdel(self.key, self.instance)
        except Exception:
            logger.warning("快照版本心跳等待自动过期")
