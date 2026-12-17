"""调用日志写入器：内存队列批量落库，与请求路径解耦。

- 请求路径只 enqueue（内存操作，微秒级）；
- 后台任务批量 INSERT（200ms 或 100 条一批）；
- 队列满（默认 10000）时丢弃最旧并计数告警——日志不能拖垮调用面；
- 批量回写 api_keys.last_used_at；
- 停机时 flush 剩余（最多 2s）。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections import deque
from typing import Any

from psycopg_pool import AsyncConnectionPool

from app.repositories import call_logs_repo, keys_repo, systems_repo

logger = logging.getLogger("aigw.sink")


class LogSink:
    def __init__(
        self, pool: AsyncConnectionPool, *, max_queue: int = 10000, batch_size: int = 100, flush_ms: int = 200
    ) -> None:
        self.pool = pool
        self.max_queue = max_queue
        self.batch_size = batch_size
        self.flush_ms = flush_ms
        self._queue: deque[dict[str, Any]] = deque()
        self._lock = asyncio.Lock()
        self._task: asyncio.Task | None = None
        self._stopped = asyncio.Event()
        self.dropped = 0
        self.written = 0
        self.write_errors = 0

    def enqueue(self, row: dict[str, Any]) -> None:
        """热路径调用：只进内存队列。满则丢最旧。"""
        if len(self._queue) >= self.max_queue:
            self._queue.popleft()
            self.dropped += 1
            if self.dropped % 100 == 1:
                logger.warning("call-log 队列溢出，已丢弃 %d 条", self.dropped)
        self._queue.append(row)

    async def _flush_once(self) -> int:
        async with self._lock:
            batch: list[dict[str, Any]] = []
            while self._queue and len(batch) < self.batch_size:
                batch.append(self._queue.popleft())
        if not batch:
            return 0
        try:
            async with self.pool.connection() as conn, conn.transaction():
                written = await call_logs_repo.insert_logs_batch(conn, batch)
                key_ids = sorted({row["api_key_id"] for row in batch if row.get("api_key_id")})
                if key_ids:
                    await keys_repo.touch_last_used(conn, key_ids)
                # 模块/使用人捕获：同事务 upsert 去重维表（秒级可见，供路由策略下拉）
                pairs = await capture_dimension_rows(conn, batch)
                if pairs:
                    logger.debug("维度捕获：模块/使用人 upsert %d 对", pairs)
            self.written += written
            return written
        except Exception as exc:  # noqa: BLE001 - 日志写入失败不能影响调用面；计数告警
            self.write_errors += len(batch)
            logger.error("call-log 批量写入失败（%d 条丢失）：%s", len(batch), type(exc).__name__)
            return 0

    async def _loop(self) -> None:
        while not self._stopped.is_set():
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stopped.wait(), timeout=self.flush_ms / 1000)
            await self._flush_once()

    async def start(self) -> None:
        self._task = asyncio.create_task(self._loop(), name="call-log-sink")

    async def stop(self, *, flush_timeout: float = 2.0) -> None:
        self._stopped.set()
        if self._task:
            self._task.cancel()
        try:
            await asyncio.wait_for(self._drain(), timeout=flush_timeout)
        except TimeoutError:
            logger.warning("停机 flush 超时，队列残留 %d 条", len(self._queue))

    async def _drain(self) -> None:
        while self._queue:
            if await self._flush_once() == 0:
                break

    @property
    def pending(self) -> int:
        return len(self._queue)


async def capture_dimension_rows(conn, batch: list[dict[str, Any]]) -> int:
    """从当批日志提取 distinct (system, module) / (system, user) upsert 维表。

    热路径零成本（随日志事务顺带）；10 分钟 worker 为兜底重扫。
    """
    modules: set[tuple[str, str]] = set()
    users: dict[tuple[str, str], str | None] = {}
    for row in batch:
        system_code = row.get("system_code")
        if not system_code:
            continue
        module = row.get("module")
        if module:
            modules.add((system_code, module))
        login = row.get("user_login")
        if login:
            key = (system_code, login)
            # 同批同人多次出现：user_name 取非空的那个
            if key not in users or (not users[key] and row.get("user_name")):
                users[key] = row.get("user_name")
    count = 0
    for system_code, module in modules:
        await systems_repo.upsert_module(conn, system_code, module)
        count += 1
    for (system_code, login), user_name in users.items():
        await systems_repo.upsert_user(conn, system_code, login, user_name)
        count += 1
    return count
