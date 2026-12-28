"""调用策略交接回归：使用真实 Lua 脚本和模拟 HTTP 上游。"""

import time

import fakeredis.aioredis
import httpx
import pytest
import respx
from conftest import CHAT_PAYLOAD, UPSTREAM_BASE, invoke_headers, wait_sink

from app.domain.enums import Endpoint
from app.gateway.breaker import BreakerConfig, CircuitBreaker
from app.gateway.context import CallContext
from app.gateway.executor import UpstreamTarget, UsageAccumulator
from app.gateway.key_auth import KeyIdentity
from app.gateway.pipeline import GatewayPipeline
from app.gateway.policies import PolicyEngine, RateLimited
from app.gateway.ratelimit import RateLimiter
from app.gateway.source_fields import extract_source_fields
from app.runtime.snapshot import SnapshotStore
from app.services.routing_service import trial_decision


@pytest.fixture
async def redis_client():
    async with fakeredis.aioredis.FakeRedis() as client:
        yield client


def rule(layer, threshold, action="REJECT"):
    return dict(
        layer=layer,
        target_key=f"{layer}:x",
        threshold=threshold,
        action=action,
        metric="RPM",
        window_unit="MINUTE",
        is_enabled=True,
    )


@pytest.mark.asyncio
async def test_trial_checks_all_counters_without_increment(redis_client):
    limiter = RateLimiter(redis_client)
    rules = [rule("USER", 2), rule("SYSTEM", 3)]
    snapshot = SnapshotStore(master_key=b"")
    snapshot.apply_rows({"routing_rules": rules})
    for _ in range(3):
        await limiter.check_and_consume(rules[1:])
    decision = await trial_decision(snapshot, limiter, alias="", system_code="x", module="", user="X", key_prefix="")
    item = decision["items"][0]
    assert item["effective"]["layer"] == "USER"
    assert [hit["layer"] for hit in item["blocked_by"]] == ["SYSTEM"]
    assert await limiter.check_and_consume(rules) == (False, {**rules[1], "usage": 3})
    assert await limiter.read_usage(rules[0]) == 0


@pytest.mark.asyncio
async def test_personal_trial_uses_bound_employee_for_kills(redis_client):
    snapshot = SnapshotStore(master_key=b"")
    snapshot.apply_rows(
        {
            "api_keys": [
                {"key_hash": "dummy", "key_prefix": "prefix", "owner_type": "PERSONAL", "bound_staff_id": "staff"}
            ],
            "staff": [{"id": "staff", "zr_employee_no": "X"}],
            "routing_kills": [{"target_key": "USER:x", "layer": "USER", "reason": "test"}],
        }
    )
    decision = await trial_decision(
        snapshot, RateLimiter(redis_client), alias="", system_code="", module="", user="other", key_prefix="prefix"
    )
    assert decision["kill"]["target_key"] == "USER:x"


@pytest.mark.asyncio
@pytest.mark.parametrize("window", ["MINUTE", "DAY"])
async def test_alerts_keep_counting_after_first_hit(redis_client, window):
    limiter = RateLimiter(redis_client)
    rules = [rule("USER", 1, "ALERT"), rule("SYSTEM", 3, "ALERT")]
    for row in rules:
        row["window_unit"] = window
    for _ in range(4):
        hits = await limiter.alert_hits(rules)
    assert hits == [{**row, "usage": 3} for row in rules]
    assert all("usage" not in row for row in rules)
    assert [await limiter.read_usage(row) for row in rules] == [4, 4]


@pytest.mark.asyncio
async def test_half_open_probe_reserved_only_for_actual_attempt(redis_client):
    breaker = CircuitBreaker(redis_client, BreakerConfig())
    await redis_client.set("aigw:cb:ch:a:open", time.time() - 1)
    await redis_client.set("aigw:cb:cm:b:open", time.time() + 30)
    assert await breaker.can_try("ch:a")
    async with breaker.attempt(["ch:a", "cm:b"]) as acquired:
        assert not acquired
    async with breaker.attempt(["ch:a", "cm:c"]) as acquired:
        assert acquired
        assert not await breaker.can_try("ch:a")
    assert await breaker.can_try("ch:a")


def test_split_and_incomplete_usage():
    usage = UsageAccumulator()
    usage.observe({"prompt_tokens": 10, "total_tokens": 10})
    usage.observe({"completion_tokens": 4})
    counts, source = usage.finish({}, "")
    assert counts["total_tokens"] == 14
    assert source == "UPSTREAM"
    usage = UsageAccumulator()
    usage.observe({"prompt_tokens": 10, "total_tokens": 14})
    assert usage.finish({}, "")[0]["completion_tokens"] == 4
    usage = UsageAccumulator()
    usage.observe({"prompt_tokens": 10, "completion_tokens": None})
    assert usage.finish({}, "hello")[1] == "ESTIMATED"


class InterruptedStream(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b'data: {"choices":[{"delta":{"content":"hello"}}]}\n\n'
        raise httpx.ReadError("disconnected")


@pytest.mark.asyncio
@pytest.mark.parametrize("close_early", [True, False])
async def test_interruption_preserves_usage_and_failure_status(redis_client, close_early):
    transport = httpx.MockTransport(lambda request: httpx.Response(200, stream=InterruptedStream()))
    async with httpx.AsyncClient(transport=transport) as client:
        pipeline = GatewayPipeline(
            snapshot=SnapshotStore(master_key=b""),
            limiter=RateLimiter(redis_client),
            breaker=CircuitBreaker(redis_client, BreakerConfig()),
            sink=None,
            http_client=client,
            pepper="",
        )
        ctx = call_context()
        target = UpstreamTarget("https://example.test", "unused", "model", "a", "b")
        stream = pipeline.invoke_stream(ctx, [target], {})
        assert b"hello" in await anext(stream)
        if not close_early:
            assert b"UPSTREAM_ERROR" in await anext(stream)
        await stream.aclose()
    assert ctx.attempts[-1]["status"] == ("ABORTED" if close_early else "FAILED")
    assert ctx.usage_source == "ESTIMATED"
    assert ctx.usage["completion_tokens"] > 0


@pytest.mark.asyncio
async def test_stale_feedback_cannot_take_over_another_probe(redis_client):
    breaker = CircuitBreaker(redis_client, BreakerConfig())
    await redis_client.set("aigw:cb:ch:a:open", time.time() - 1)
    async with breaker.attempt(["ch:a"]) as old:
        assert old
        await redis_client.delete("aigw:cb:ch:a:probe")
        async with breaker.attempt(["ch:a"]) as current:
            assert current
            await breaker.record_success("ch:a", old)
            await breaker.record_failure("ch:a", old)
            assert await redis_client.get("aigw:cb:ch:a:probe") == current.encode()
            await breaker.record_success("ch:a", current)
            assert await breaker.can_try("ch:a")


@pytest.mark.realpg
async def test_interrupted_stream_settles_partial_usage(gateway_env):
    client = gateway_env["client"]
    with respx.mock:
        respx.post(f"{UPSTREAM_BASE}/v1/chat/completions").mock(
            return_value=httpx.Response(200, stream=InterruptedStream())
        )
        response = client.post(
            "/v1/chat/completions",
            json={**CHAT_PAYLOAD, "stream": True},
            headers=invoke_headers(gateway_env["key"]["plaintext"]),
        )
    assert "UPSTREAM_ERROR" in response.text
    await wait_sink(client)
    async with gateway_env["pool"].connection() as conn:
        cursor = await conn.execute(
            "SELECT status, usage_source, completion_tokens, cost_status, total_cost "
            "FROM model_call_logs WHERE request_id = %s",
            (response.headers["x-request-id"],),
        )
        row = await cursor.fetchone()
    assert row["status"] == "UPSTREAM_ERROR"
    assert row["usage_source"] == "ESTIMATED"
    assert row["completion_tokens"] > 0
    assert row["cost_status"] == "PENDING_REVIEW"
    assert row["total_cost"] > 0


@pytest.mark.asyncio
async def test_busy_first_candidate_does_not_consume_retry_or_unused_probe(redis_client):
    breaker = CircuitBreaker(redis_client, BreakerConfig())
    for name in ("first", "last"):
        await redis_client.set(f"aigw:cb:ch:{name}:open", time.time() - 1)
    targets = [
        UpstreamTarget("https://example.test", "unused", name, name, name) for name in ("first", "second", "last")
    ]
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"model": "second"}))
    async with httpx.AsyncClient(transport=transport) as client:
        pipeline = GatewayPipeline(
            snapshot=SnapshotStore(master_key=b""),
            limiter=RateLimiter(redis_client),
            breaker=breaker,
            sink=None,
            http_client=client,
            pepper="",
            max_retries=0,
        )
        ctx = call_context()
        async with breaker.attempt(["ch:first"]) as acquired:
            assert acquired
            status, _ = await pipeline.invoke_non_stream(ctx, targets, {})
            assert status == 200
            assert ctx.final_channel_id == "second"
            assert await breaker.can_try("ch:last")
            assert not await breaker.can_try("ch:first")


def call_context() -> CallContext:
    return CallContext(
        "test",
        KeyIdentity("id", "prefix", "SYSTEM", "MODEL", None),
        extract_source_fields({}),
        Endpoint.CHAT_COMPLETIONS,
        "demo",
        False,
        None,
        SnapshotStore(master_key=b"").current,
    )


@pytest.mark.parametrize("metric", ["TPM", "COST"])
async def test_read_only_limit_rejection_does_not_consume_requests(redis_client, metric):
    limiter = RateLimiter(redis_client)
    engine = PolicyEngine(SnapshotStore(master_key=b""), limiter, "")
    ctx = call_context()
    rpm = rule("USER", 2)
    check = {**rule("SYSTEM", 5), "metric": metric}
    ctx.limit_rules = [rpm, check]
    await limiter.record_post_usage([check], tokens=4, cost=5)
    with pytest.raises(RateLimited):
        await engine.check_limits(ctx, est_tokens=2)
    assert await limiter.read_usage(rpm) == 0
    assert len(ctx.decision_trace) == 1
    hit = ctx.decision_trace[0]
    assert hit["result"] == "REJECT" and hit["metric"] == metric
    assert hit["threshold"] == 5
    assert hit["usage"] == (4 if metric == "TPM" else 5)
    assert "target_key" not in hit


async def test_alert_and_enforcement_order(redis_client):
    limiter = RateLimiter(redis_client)
    engine = PolicyEngine(SnapshotStore(master_key=b""), limiter, "")
    ctx = call_context()
    alert = rule("USER", 1, "ALERT")
    rpm = rule("SYSTEM", 2)
    ctx.limit_rules = [rpm, {**rpm, "metric": "COST"}, alert, {**rpm, "metric": "TPM"}]
    await limiter.alert_hits([alert])
    await engine.check_limits(ctx, est_tokens=2)
    assert [step["stage"] for step in ctx.decision_trace] == ["ALERT", "TOKEN", "COST", "REQUEST"]
    assert ctx.decision_trace[0]["result"] == "WARN"
    assert await limiter.read_usage(rpm) == 1
