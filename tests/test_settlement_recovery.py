"""进程重启、部分扣量、提交回执丢失与 Redis 故障下的结算恢复。"""

import asyncio
import time
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock

import fakeredis.aioredis
import pytest
from lunz.core.timeutil import utcnow

from app.domain.enums import Endpoint
from app.gateway.context import CallContext
from app.gateway.key_auth import KeyIdentity
from app.gateway.ratelimit import RateLimiter
from app.gateway.settlement import Settlement
from app.gateway.sink import LogSink
from app.gateway.source_fields import extract_source_fields
from app.runtime.snapshot import SnapshotStore


@pytest.fixture
async def redis():
    async with fakeredis.aioredis.FakeRedis(decode_responses=True) as client:
        yield client


def row() -> dict:
    now = utcnow()
    return {
        "created_at": now,
        "finished_at": now,
        "request_id": "shared-request-id",
        "is_stream": False,
        "endpoint": "/v1/chat/completions",
        "status": "SUCCESS",
        "latency_ms": 10,
        "total_tokens": 17,
        "total_cost": Decimal("0.12500000"),
    }


def rules() -> list[dict]:
    return [
        {
            "metric": metric,
            "window_unit": window,
            "layer": "SYSTEM",
            "target_key": "SYSTEM:demo",
            "threshold": Decimal("123.45"),
            "action": "REJECT",
        }
        for metric, window in (("TPM", "MINUTE"), ("COST", "DAY"), ("TOKENS", "MONTH"))
    ]


async def counts(pool) -> tuple[int, int]:
    async with pool.connection() as conn:
        cur = await conn.execute(
            """SELECT (SELECT count(*) FROM model_call_logs) AS logs,
                      (SELECT count(*) FROM usage_retries) AS retries"""
        )
        result = await cur.fetchone()
        return result["logs"], result["retries"]


async def test_usage_replays_only_missing_counters(redis):
    limiter = RateLimiter(redis)
    checks = rules()
    instant = time.time()
    for group in (checks[:2], checks, checks):
        await limiter.record_post_usage(group, tokens=17, cost=0.125, event_id="event", occurred_at=instant)
    assert [await limiter.read_usage(r) for r in checks] == [17, 0.125, 17]


async def test_expired_usage_cannot_charge_new_windows(redis, monkeypatch):
    limiter = RateLimiter(redis)
    # 北京时间 2 月 1 日零点，跨日、跨月，分钟窗口也过期。
    current = datetime(2026, 1, 31, 16, 0, 1, tzinfo=UTC).timestamp()
    monkeypatch.setattr(time, "time", lambda: current)
    checks = rules()
    await limiter.record_post_usage(checks, tokens=17, cost=0.125, event_id="old", occurred_at=current - 70)
    assert [await limiter.read_usage(r) for r in checks] == [0, 0, 0]
    await limiter.record_post_usage(checks, tokens=17, cost=0.125, event_id="now", occurred_at=current)
    assert [await limiter.read_usage(r) for r in checks] == [17, 0.125, 17]


@pytest.mark.realpg
async def test_restart_before_enqueue_and_after_commit(db_pool, migrated_dsn, redis):
    limiter = RateLimiter(redis)
    original = LogSink(db_pool, limiter)
    event = await original.stage(row(), rules())
    await limiter.record_post_usage(
        rules()[:2],
        tokens=17,
        cost=0.125,
        event_id=event.row["ext"]["settlement_id"],
        occurred_at=event.row["created_at"].timestamp(),
    )
    # 暂存后、入内存队列前进程退出。模拟租约到期。
    await redis.zadd(original.key, {event.payload: 0})
    restarted = LogSink(db_pool, limiter)
    await restarted._recover()
    assert await counts(db_pool) == (1, 1)
    await restarted._retry_usage()
    assert await counts(db_pool) == (1, 0)
    assert [await limiter.read_usage(r) for r in rules()] == [17, 0.125, 17]
    # PG 已提交但回执丢失，另一个进程再次领取同一事件。
    await redis.zadd(original.key, {event.payload: 0})
    await original._recover()
    assert await counts(db_pool) == (1, 0)
    assert await redis.zcard(original.key) == 0


@pytest.mark.realpg
async def test_queue_overflow_and_database_failure_preserve_events(db_pool, migrated_dsn, redis, monkeypatch):
    limiter = RateLimiter(redis)
    sink = LogSink(db_pool, limiter, max_queue=1)
    events = [await sink.stage(row(), []) for _ in range(2)]
    for event in events:
        await sink.submit(event)
    assert sink.pending == 1 and sink.dropped == 0
    with monkeypatch.context() as m:
        m.setattr(sink, "_commit", AsyncMock(side_effect=ConnectionError()))
        await sink._flush_once()
    assert await redis.zcard(sink.key) == 2
    # 写入失败的事件提前重试，仅溢出的事件仍按崩溃租约领取。
    first_due, overflow_due = await redis.zmscore(sink.key, [event.payload for event in events])
    assert first_due < overflow_due
    await redis.zadd(sink.key, {event.payload: 0 for event in events})
    await sink._recover()
    assert await counts(db_pool) == (2, 0)
    assert await redis.zcard(sink.key) == 0


@pytest.mark.realpg
async def test_redis_outage_persists_retry_with_log(db_pool, migrated_dsn, redis, monkeypatch):
    sink = LogSink(db_pool, RateLimiter(redis))
    with monkeypatch.context() as m:
        m.setattr(redis, "zadd", AsyncMock(side_effect=ConnectionError()))
        event = await sink.stage(row(), rules())
        assert event.payload is None
        task = asyncio.create_task(sink.submit(event))
        await asyncio.sleep(0)
        await sink._flush_once()
        await task
        assert event.committed.is_set()
    assert await counts(db_pool) == (1, 1)
    restored = LogSink(db_pool, RateLimiter(redis))
    await asyncio.gather(sink._retry_usage(), restored._retry_usage())
    assert await counts(db_pool) == (1, 0)
    assert [await restored.limiter.read_usage(r) for r in rules()] == [17, 0.125, 17]


@pytest.mark.realpg
async def test_bad_row_does_not_block_neighbors(db_pool, migrated_dsn, redis):
    sink = LogSink(db_pool, RateLimiter(redis))
    for log in (row(), {**row(), "status": "x" * 100}, row()):
        await sink.submit(await sink.stage(log, []))
    await sink._flush_once()
    assert await counts(db_pool) == (2, 0)
    assert sink.write_errors == 1
    assert await redis.zcard(sink.key) == 1


@pytest.mark.realpg
async def test_confirmed_event_cleans_markers_and_cannot_be_replayed(db_pool, migrated_dsn, redis):
    sink = LogSink(db_pool, RateLimiter(redis))
    event = await sink.stage(row(), rules())
    await sink.limiter.record_post_usage(
        rules(),
        tokens=17,
        cost=0.125,
        event_id=event.row["ext"]["settlement_id"],
        occurred_at=event.row["created_at"].timestamp(),
    )
    event.usage_done = True
    assert len(await redis.keys("*:settled:*")) == 2
    await sink.submit(event)
    await sink._flush_once()
    assert not await redis.keys("*:settled:*")
    await redis.zadd(sink.key, {event.payload: 0})
    await sink._recover()
    await sink._retry_usage()
    assert await counts(db_pool) == (1, 0)
    assert [await sink.limiter.read_usage(r) for r in rules()] == [17, 0.125, 17]


@pytest.mark.realpg
async def test_concurrent_consumers_write_only_one_log_and_one_retry(db_pool, migrated_dsn, redis):
    sink = LogSink(db_pool, RateLimiter(redis))
    other = LogSink(db_pool, RateLimiter(redis))
    event = await sink.stage(row(), rules())
    await asyncio.gather(sink._commit([event]), other._commit([event]))
    assert await counts(db_pool) == (1, 1)
    await sink._retry_usage()
    assert await counts(db_pool) == (1, 0)
    assert [await sink.limiter.read_usage(r) for r in rules()] == [17, 0.125, 17]


@pytest.mark.realpg
async def test_live_settlement_recovers_after_partial_counter_failure(db_pool, migrated_dsn, redis, monkeypatch):
    limiter = RateLimiter(redis)
    sink = LogSink(db_pool, limiter)
    ctx = CallContext(
        request_id="live-failure",
        identity=KeyIdentity("AK0000000001", "prefix", "SYSTEM", "MODEL", None),
        source=extract_source_fields({}),
        endpoint=Endpoint.CHAT_COMPLETIONS,
        alias="demo",
        is_stream=False,
        client_ip=None,
        snapshot=SnapshotStore(master_key=b"").current,
        usage={"prompt_tokens": 17, "total_tokens": 17},
        limit_rules=rules(),
    )
    original = limiter.record_post_usage

    async def fail_after_first(items, **kwargs):
        await original(items[:1], **kwargs)
        raise ConnectionError()

    with monkeypatch.context() as m:
        m.setattr(limiter, "record_post_usage", fail_after_first)
        await Settlement(limiter, sink).finish(ctx, "SUCCESS")
    assert await limiter.read_usage(rules()[0]) == 17
    assert await limiter.read_usage(rules()[2]) == 0
    await sink._flush_once()
    assert await counts(db_pool) == (1, 1)
    await LogSink(db_pool, limiter)._retry_usage()
    assert await counts(db_pool) == (1, 0)
    assert [await limiter.read_usage(r) for r in rules()] == [17, 0, 17]
