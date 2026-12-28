"""调用日志批量落库。Redis 暂存至 PostgreSQL 提交，重启后自动领取未确认事件。"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import uuid4

import psycopg
from psycopg_pool import AsyncConnectionPool

from app.gateway.ratelimit import RateLimiter, compile_rule
from app.repositories import call_logs_repo, keys_repo, systems_repo, usage_retries_repo

logger = logging.getLogger("aigw.sink")

# 提交后才移除；进程崩溃或回执丢失时，下一进程可在租约到期后重放。
_CLAIM = """
local rows = redis.call('ZRANGEBYSCORE', KEYS[1], '-inf', ARGV[1], 'LIMIT', 0, ARGV[2])
for _, payload in ipairs(rows) do
    redis.call('ZADD', KEYS[1], ARGV[3], payload)
end
return rows
"""


@dataclass
class Delivery:
    row: dict[str, Any]
    rules: list[dict[str, Any]]
    payload: str | None = None
    committed: asyncio.Event | None = None
    usage_done: bool = False
    recovered: bool = False

    @classmethod
    def decode(cls, payload: str) -> Delivery:
        row, rules = json.loads(payload)
        for key in ("created_at", "finished_at"):
            if row.get(key):
                row[key] = datetime.fromisoformat(row[key])
        for key in ("input_cost", "output_cost", "total_cost"):
            if row.get(key) is not None:
                row[key] = Decimal(row[key])
        return cls(row, rules, payload, recovered=True)


class LogSink:
    def __init__(
        self,
        pool: AsyncConnectionPool,
        limiter: RateLimiter,
        *,
        max_queue: int = 10000,
        batch_size: int = 100,
        flush_ms: int = 200,
    ) -> None:
        self.pool = pool
        self.limiter = limiter
        self.redis = limiter.redis
        self.key = limiter.prefix + "log:pending"
        self.max_queue = max_queue
        self.batch_size = batch_size
        self.flush_ms = flush_ms
        self._queue: deque[Delivery] = deque()
        self._task: asyncio.Task | None = None
        self._stopped = asyncio.Event()
        self._wake = asyncio.Event()
        self._retry_task: asyncio.Task | None = None
        self.dropped = self.written = self.write_errors = 0

    async def stage(self, row: dict[str, Any], rules: list[dict[str, Any]]) -> Delivery:
        """在扣量前保存重放所需数据，不保存请求正文、密钥或上游响应。"""
        row["ext"] = {**(row.get("ext") or {}), "settlement_id": uuid4().hex}
        fields = ("layer", "target_key", "metric", "window_unit", "threshold", "action")
        usage_rules = [{k: r[k] for k in fields} for r in rules if r["metric"] in ("TPM", "TOKENS", "COST")]
        for rule in usage_rules:
            rule["threshold"] = str(rule["threshold"])
        event = Delivery(row, usage_rules)
        try:
            payload = json.dumps([row, usage_rules], default=str, ensure_ascii=False, separators=(",", ":"))
            async with asyncio.timeout(1):
                await self.redis.zadd(self.key, {payload: time.time() + 10})
            event.payload = payload
        except Exception as exc:
            logger.warning("日志暂存失败，转本地队列：%s", type(exc).__name__)
        return event

    async def submit(self, event: Delivery) -> None:
        """Redis 暂存失败时，唤醒批写任务并限时等待日志与补记记录提交。"""
        if event.payload is not None:
            self.enqueue(event)
            return
        event.committed = asyncio.Event()
        self.enqueue(event)
        self._wake.set()
        try:
            await asyncio.wait_for(event.committed.wait(), timeout=1)
        except TimeoutError:
            logger.warning("暂存降级后未及时收到数据库回执，事件 %s", event.row["ext"]["settlement_id"])

    def enqueue(self, event: Delivery) -> None:
        if len(self._queue) >= self.max_queue:
            if event.payload:
                return  # Redis 已持有，租约到期后领取。
            for queued in self._queue:
                if queued.payload:
                    self._queue.remove(queued)
                    break
            else:
                self.dropped += 1
                logger.error("Redis 不可用且日志队列已满，丢失 %d 条", self.dropped)
                return
        self._queue.append(event)
        if len(self._queue) >= self.batch_size:
            self._wake.set()

    async def _commit(self, batch: list[Delivery]) -> None:
        async with self.pool.connection() as conn, conn.transaction():
            rows = await call_logs_repo.unwritten_events(conn, [event.row for event in batch])
            written = await call_logs_repo.insert_logs_batch(conn, rows)
            fresh = {row["ext"]["settlement_id"] for row in rows}
            for event in batch:
                if event.rules and not event.usage_done and event.row["ext"]["settlement_id"] in fresh:
                    await usage_retries_repo.save(conn, event.row, event.rules)
            key_ids = sorted({row["api_key_id"] for row in rows if row.get("api_key_id")})
            if key_ids:
                await keys_repo.touch_last_used(conn, key_ids)
            await capture_dimension_rows(conn, rows)
        self.written += written
        for event in batch:
            if event.committed:
                event.committed.set()
        payloads = [event.payload for event in batch if event.payload]
        if payloads:
            try:
                async with asyncio.timeout(1):
                    await self.redis.zrem(self.key, *payloads)
                    # 仅首次入库且同步扣量成功的事件没有待重试任务。重放方必须保留原标记。
                    markers = []
                    for event in batch:
                        event_id = event.row["ext"]["settlement_id"]
                        if not event.usage_done or event_id not in fresh:
                            continue
                        for raw in event.rules:
                            if raw["window_unit"] in ("DAY", "MONTH"):
                                rule = compile_rule(
                                    raw, prefix=self.limiter.prefix, now=event.row["created_at"].timestamp()
                                )
                                markers.append(f"{rule.redis_key}:settled:{event_id}")
                    if markers:
                        await self.redis.delete(*markers)
            except Exception:
                logger.warning("日志已入库，Redis 回执或标记清理失败，等待重放或过期")

    async def _write_guarded(self, batch: list[Delivery]) -> None:
        try:
            await self._commit(batch)
        except Exception as exc:
            if len(batch) > 1 and isinstance(exc, psycopg.DataError | psycopg.IntegrityError | ValueError | TypeError):
                mid = len(batch) // 2
                await self._write_guarded(batch[:mid])
                await self._write_guarded(batch[mid:])
                return
            # 明确的连接故障无需等待崩溃租约到期。XX 避免复活已被并发确认的事件。
            if isinstance(exc, ConnectionError | psycopg.OperationalError):
                due = time.time() + 1
                updates = {event.payload: due for event in batch if event.payload and not event.recovered}
                if updates:
                    try:
                        async with asyncio.timeout(1):
                            await self.redis.zadd(self.key, updates, xx=True)
                    except Exception:
                        logger.warning("无法提前调度日志重试，将按原租约恢复")
            self.write_errors += len(batch)
            logger.error("日志写入失败，等待重试（%d 条）：%s", len(batch), type(exc).__name__)
            for event in batch:
                if not event.payload:
                    self.enqueue(event)

    async def _flush_once(self) -> int:
        batch = [self._queue.popleft() for _ in range(min(self.batch_size, len(self._queue)))]
        if not batch:
            return 0
        try:
            await self._write_guarded(batch)
        except asyncio.CancelledError:
            self._queue.extendleft(event for event in reversed(batch) if not event.payload)
            raise
        return len(batch)

    async def _recover(self) -> None:
        now = time.time()
        async with asyncio.timeout(2):
            payloads = await self.redis.eval(_CLAIM, 1, self.key, now, self.batch_size, now + 30)
        batch = []
        for raw in payloads:
            try:
                batch.append(Delivery.decode(raw.decode() if isinstance(raw, bytes) else raw))
            except (TypeError, ValueError, KeyError, ArithmeticError):
                logger.error("无法解析暂存日志，保留原记录")
        if batch:
            await self._write_guarded(batch)

    async def _retry_usage(self) -> None:
        async with self.pool.connection() as conn:
            rows = await usage_retries_repo.claim(conn, self.batch_size)
        done = []
        for row in rows:
            try:
                async with asyncio.timeout(2):
                    await self.limiter.record_post_usage(
                        row["rules"],
                        tokens=row["tokens"],
                        cost=float(row["cost"]),
                        event_id=row["event_id"].hex,
                        occurred_at=row["occurred_at"].timestamp(),
                    )
                done.append(row["event_id"])
            except Exception as exc:
                logger.warning("补记仍未成功：%s", type(exc).__name__)
        if done:
            async with self.pool.connection() as conn:
                await usage_retries_repo.complete(conn, done)

    async def _retry_loop(self) -> None:
        while not self._stopped.is_set():
            for work in (self._recover, self._retry_usage):
                try:
                    await work()
                except Exception as exc:
                    logger.warning("结算恢复暂停：%s", type(exc).__name__)
            await asyncio.sleep(2)

    async def _loop(self) -> None:
        while not self._stopped.is_set():
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), timeout=self.flush_ms / 1000)
            self._wake.clear()
            errors = self.write_errors
            await self._flush_once()
            if errors != self.write_errors:
                await asyncio.sleep(1)
            elif len(self._queue) >= self.batch_size:
                self._wake.set()

    async def start(self) -> None:
        self._task = asyncio.create_task(self._loop(), name="call-log-sink")
        self._retry_task = asyncio.create_task(self._retry_loop(), name="settlement-recovery")

    async def stop(self, *, flush_timeout: float = 2.0) -> None:
        self._stopped.set()
        self._wake.set()
        if self._retry_task:
            self._retry_task.cancel()
            await asyncio.gather(self._retry_task, return_exceptions=True)
        try:
            async with asyncio.timeout(flush_timeout):
                if self._task:
                    await self._task
                while self._queue:
                    count = len(self._queue)
                    await self._flush_once()
                    if len(self._queue) >= count:
                        break
        except TimeoutError:
            logger.warning("停机 flush 超时，队列残留 %d 条", len(self._queue))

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
