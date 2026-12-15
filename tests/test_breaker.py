"""熔断器半开行为与限流原子性：fakeredis 直驱。"""

from __future__ import annotations

import time

import fakeredis.aioredis
import pytest

from app.gateway.breaker import BreakerConfig, CircuitBreaker
from app.gateway.ratelimit import RateLimiter

pytestmark = pytest.mark.asyncio


@pytest.fixture()
async def redis():
    client = fakeredis.aioredis.FakeRedis()
    yield client
    await client.aclose()


class TestBreakerHalfOpen:
    async def test_probe_failure_reopens(self, redis) -> None:
        """半开试探失败必须重开一个周期（修复前：OPEN 到期后每个请求都变试探，击穿放大）。"""
        breaker = CircuitBreaker(redis, BreakerConfig(failure_threshold=2, window_seconds=60, open_seconds=1))
        target = "cm:test"

        # 连续失败打开熔断
        for _ in range(2):
            await breaker.record_failure(target)
        # OPEN 期不可用
        assert await breaker.is_available(target) is False

        # OPEN 到期（时间戳改到过去但 key 仍在），第一个请求拿到试探权
        await redis.set("aigw:cb:" + target + ":open", str(time.time() - 1))
        assert await breaker.is_available(target) is True  # 拿到试探
        # 试探期间其他请求拿不到（只允许一个试探）
        assert await breaker.is_available(target) is False

        # 试探失败：重开一个周期——open key 必须重新存在
        await breaker.record_failure(target)
        assert await redis.get("aigw:cb:" + target + ":open") is not None, "试探失败未重开熔断"
        assert await breaker.is_available(target) is False

    async def test_probe_success_closes(self, redis) -> None:
        breaker = CircuitBreaker(redis, BreakerConfig(failure_threshold=2, window_seconds=60, open_seconds=30))
        target = "cm:test"
        for _ in range(2):
            await breaker.record_failure(target)
        await redis.set("aigw:cb:" + target + ":open", str(time.time() - 1))
        assert await breaker.is_available(target) is True
        await breaker.record_success(target)
        # 全部清空，后续可用
        assert await breaker.is_available(target) is True
        assert await redis.get("aigw:cb:" + target + ":fails") is None


class TestRateLimitAtomicity:
    async def test_reject_does_not_partially_consume(self, redis) -> None:
        """多规则批量准入：被严规则拒绝时，宽规则的计数不得增长（修复前逐条扣减导致漂移）。"""
        limiter = RateLimiter(redis)
        rules = [
            # 宽规则先判（10 次）
            {
                "layer": "SYSTEM",
                "target_key": "SYSTEM:crm",
                "metric": "RPM",
                "window_unit": "MINUTE",
                "threshold": 10,
                "action": "REJECT",
            },
            # 严规则后判（1 次）
            {
                "layer": "USER",
                "target_key": "USER:crm:u1",
                "metric": "RPM",
                "window_unit": "MINUTE",
                "threshold": 1,
                "action": "REJECT",
            },
        ]
        # 第一次：两条都过，各计 1
        allowed, _ = await limiter.check_and_consume(rules)
        assert allowed is True
        # 第二次：严规则拒——宽规则计数不得再涨（仍为 1）
        allowed, hit = await limiter.check_and_consume(rules)
        assert allowed is False
        assert hit["layer"] == "USER"

        # 直查宽规则的滑动窗计数：修复前会是 2（部分扣减），原子实现必须仍是 1
        wide_key = "aigw:rl:SYSTEM:crm:RPM:MINUTE:sliding"
        count = await redis.zcard(wide_key)
        assert count == 1, f"宽规则被部分扣减（计数={count}，期望 1）"

    async def test_zero_rules_pass(self, redis) -> None:
        limiter = RateLimiter(redis)
        allowed, hit = await limiter.check_and_consume([])
        assert allowed is True and hit is None

    async def test_fixed_window_in_batch(self, redis) -> None:
        """固定窗（日/月）与滑动窗混合批量：固定窗 threshold=2，第三次拒。"""
        limiter = RateLimiter(redis)
        rules = [
            {
                "layer": "SYSTEM",
                "target_key": "SYSTEM:crm",
                "metric": "REQUESTS",
                "window_unit": "DAY",
                "threshold": 2,
                "action": "REJECT",
            },
        ]
        assert (await limiter.check_and_consume(rules))[0] is True
        assert (await limiter.check_and_consume(rules))[0] is True
        allowed, hit = await limiter.check_and_consume(rules)
        assert allowed is False and hit["window_unit"] == "DAY"
