"""限额与熔断测试（fakeredis + Lua）。"""

from __future__ import annotations

import random

import fakeredis.aioredis
import pytest

from app.gateway.breaker import BreakerConfig, CircuitBreaker
from app.gateway.ratelimit import RateLimiter, compile_rule


@pytest.fixture()
def redis():
    return fakeredis.aioredis.FakeRedis(decode_responses=True)


def make_rule(
    metric: str,
    window: str,
    threshold: float,
    *,
    layer: str = "SYSTEM",
    target_key: str = "SYSTEM:crm",
    action: str = "REJECT",
):
    return {
        "layer": layer,
        "target_key": target_key,
        "metric": metric,
        "window_unit": window,
        "threshold": threshold,
        "action": action,
    }


class TestRateLimiter:
    async def test_rpm_allows_under_threshold(self, redis) -> None:
        limiter = RateLimiter(redis)
        rules = [make_rule("RPM", "MINUTE", 3)]
        for _ in range(3):
            allowed, hit = await limiter.check_and_consume(rules)
            assert allowed, f"hit={hit}"
        allowed, hit = await limiter.check_and_consume(rules)
        assert not allowed
        assert hit is not None and hit["metric"] == "RPM"

    async def test_day_fixed_window(self, redis) -> None:
        limiter = RateLimiter(redis)
        rules = [make_rule("REQUESTS", "DAY", 2)]
        assert (await limiter.check_and_consume(rules))[0]
        assert (await limiter.check_and_consume(rules))[0]
        assert not (await limiter.check_and_consume(rules))[0]

    async def test_token_recording_and_precheck(self, redis) -> None:
        limiter = RateLimiter(redis)
        rules = [make_rule("TPM", "MINUTE", 100)]
        # 准入时 token 预检不拒（还没用量）
        exceeded, _ = await limiter.token_usage_exceeded(rules)
        assert not exceeded
        await limiter.record_tokens(rules, 80)
        exceeded, hit = await limiter.token_usage_exceeded(rules, est_tokens=30)
        assert exceeded
        assert hit is not None

    async def test_multiple_rules_any_hit_rejects(self, redis) -> None:
        limiter = RateLimiter(redis)
        rules = [
            make_rule("RPM", "MINUTE", 100, target_key="SYSTEM:crm"),
            make_rule("RPM", "MINUTE", 1, layer="MODULE", target_key="MODULE:crm:m1"),
        ]
        assert (await limiter.check_and_consume(rules))[0]
        allowed, hit = await limiter.check_and_consume(rules)
        assert not allowed
        assert hit["target_key"] == "MODULE:crm:m1"

    async def test_metrics_filter(self, redis) -> None:
        """TPM 类不计入请求准入计数。"""
        limiter = RateLimiter(redis)
        rules = [make_rule("TPM", "MINUTE", 1)]
        for _ in range(5):
            allowed, _ = await limiter.check_and_consume(rules)
            assert allowed


class TestCircuitBreaker:
    async def test_closed_until_threshold(self, redis) -> None:
        breaker = CircuitBreaker(redis, BreakerConfig(failure_threshold=3, window_seconds=60, open_seconds=30))
        target = "cm:test1"
        assert await breaker.is_available(target)
        await breaker.record_failure(target)
        await breaker.record_failure(target)
        assert await breaker.is_available(target)
        await breaker.record_failure(target)
        assert not await breaker.is_available(target)

    async def test_success_resets(self, redis) -> None:
        breaker = CircuitBreaker(redis, BreakerConfig(failure_threshold=2, window_seconds=60, open_seconds=30))
        target = "cm:test2"
        await breaker.record_failure(target)
        await breaker.record_success(target)
        await breaker.record_failure(target)
        assert await breaker.is_available(target)

    async def test_open_expiry_probe(self, redis) -> None:
        breaker = CircuitBreaker(redis, BreakerConfig(failure_threshold=1, window_seconds=60, open_seconds=0))
        target = "cm:test3"
        await breaker.record_failure(target)
        # open_seconds=0：立即到期，第一个请求拿到试探权
        assert await breaker.is_available(target)
        # 第二个并发请求拿不到试探权
        assert not await breaker.is_available(target)


async def test_token_cache_expiration_replay_and_legacy_writer(redis):
    limiter = RateLimiter(redis)
    rule = compile_rule(make_rule("TPM", "MINUTE", 100))
    start = 1000000
    assert await limiter._token_window(rule, start, 11, start, "a") == 11
    for offset in (10, 20, 30):
        assert await limiter._token_window(rule, start + offset, 1, start + offset, str(offset)) == 11 + offset // 10
    # 同一事件重放、迟到数据和边界过期。
    assert await limiter._token_window(rule, start + 100, 11, start, "a") == 14
    assert await limiter._token_window(rule, start + 100, 7, start + 5, "late") == 21
    assert await limiter._token_window(rule, start + 60000) == 10
    assert await limiter._token_window(rule, start + 60005) == 3
    # 旧节点移除一条并追加一条，总成员数相同，不能沿用旧缓存。
    await redis.zremrangebyscore(rule.redis_key, 0, start + 10)
    await redis.zadd(rule.redis_key, {"20:legacy": start + 60010})
    assert await limiter._token_window(rule, start + 60010) == 22
    await redis.delete(f"{{{rule.redis_key}}}:tokens")
    assert await limiter._token_window(rule, start + 60010) == 22
    assert await limiter._token_window(rule, start + 60030) == 20
    assert await limiter._token_window(rule, start + 120010) == 0
    assert await limiter._token_window(rule, start + 120010, 3, start + 60010, "expired") == 0


async def test_bulk_breaker_reads_once_without_claiming_probes(redis, monkeypatch):
    from unittest.mock import Mock

    breaker = CircuitBreaker(redis, BreakerConfig())
    await redis.set(breaker._open_key("cm:1"), "9999999999")
    await redis.set(breaker._open_key("ch:a"), "1")
    await redis.set(breaker._probe_key("cm:2"), "owner")
    read = Mock(wraps=redis.mget)
    monkeypatch.setattr(redis, "mget", read)
    assert await breaker.available_targets([]) == set()
    assert await breaker.available_targets(["ch:a", "cm:1", "ch:a", "cm:2", "cm:3"]) == {"ch:a", "cm:3"}
    read.assert_called_once()
    assert len(read.call_args.args[0]) == 8
    assert await redis.get(breaker._probe_key("ch:a")) is None


@pytest.mark.parametrize("window", ["MINUTE", "HOUR"])
async def test_incremental_matches_reference_with_late_arrivals(redis, window):
    rng = random.Random(20261228)  # noqa: S311 - 可重复的窗口测试序列
    limiter = RateLimiter(redis)
    rule = compile_rule(make_rule("TOKENS", window, 1000000))
    now = 10 * rule.window_ms
    events = {}
    for i in range(250):
        now += rng.randrange(rule.window_ms // 40)
        occurred = now - rng.randrange(rule.window_ms * 11 // 10)
        value = rng.randrange(1, 10000)
        event_id = str(i)
        if i % 7 == 1:
            event_id = str(i - 1)
            occurred, value = events[event_id]
        events[event_id] = (occurred, value)
        expected = sum(amount for stamp, amount in events.values() if stamp > now - rule.window_ms)
        actual = await limiter._token_window(rule, now, value, occurred, event_id)
        assert actual == expected
        assert await limiter._token_window(rule, now) == expected
