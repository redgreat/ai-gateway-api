"""限额与熔断测试（fakeredis + Lua）。"""

from __future__ import annotations

import fakeredis.aioredis
import pytest

from app.gateway.breaker import BreakerConfig, CircuitBreaker
from app.gateway.ratelimit import RateLimiter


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
