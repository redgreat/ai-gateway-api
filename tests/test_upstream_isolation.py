"""使用本地 HTTP/1.1 上游验证慢渠道隔离与连接池排队，禁止外部网络。"""

import asyncio
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock

import fakeredis.aioredis
import httpx
import pytest

from app.config import UpstreamSettings
from app.domain.enums import Endpoint
from app.errors import NoAvailableUpstream
from app.gateway.breaker import BreakerConfig, CircuitBreaker
from app.gateway.context import CallContext
from app.gateway.executor import UpstreamTarget
from app.gateway.key_auth import KeyIdentity
from app.gateway.pipeline import GatewayPipeline
from app.gateway.source_fields import extract_source_fields
from app.runtime.snapshot import SnapshotStore


def context(*, stream=False):
    return CallContext(
        "test",
        KeyIdentity("key", "prefix", "SYSTEM", "MODEL", None),
        extract_source_fields({}),
        Endpoint.CHAT_COMPLETIONS,
        "demo",
        stream,
        None,
        SnapshotStore(master_key=b"").current,
    )


@asynccontextmanager
async def upstream(*, slow=False):
    release = asyncio.Event()
    entered = asyncio.Queue()
    tasks = set()

    async def serve(reader, writer):
        tasks.add(asyncio.current_task())
        try:
            headers = await reader.readuntil(b"\r\n\r\n")
            length = next(
                int(line.split(b":")[1]) for line in headers.splitlines() if line.lower().startswith(b"content-length:")
            )
            await reader.readexactly(length)
            entered.put_nowait(True)
            if slow:
                await release.wait()
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}"
            )
            await writer.drain()
        finally:
            writer.close()
            tasks.discard(asyncio.current_task())

    async with await asyncio.start_server(serve, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        target = UpstreamTarget(
            f"http://127.0.0.1:{port}", "unused", "demo", channel_id="slow" if slow else "fast", timeout_pool=0.1
        )
        try:
            yield target, entered, release
        finally:
            release.set()
            await asyncio.gather(*tasks, return_exceptions=True)


def make_pipeline(client, redis, limit):
    pipeline = GatewayPipeline(
        snapshot=SnapshotStore(master_key=b""),
        limiter=Mock(),
        breaker=CircuitBreaker(redis, BreakerConfig(failure_threshold=1)),
        sink=Mock(),
        http_client=client,
        pepper="",
        channel_limit=limit,
        max_retries=0,
    )
    pipeline.settlement.finish = AsyncMock()
    return pipeline


@pytest.mark.parametrize("limit", [4, 3])
async def test_slow_channel_isolation(limit):
    async with (
        upstream(slow=True) as (slow, entered, release),
        upstream() as (fast, served, _),
        fakeredis.aioredis.FakeRedis() as redis,
        httpx.AsyncClient(limits=httpx.Limits(max_connections=4), trust_env=False) as client,
    ):
        pipeline = make_pipeline(client, redis, limit)
        busy = [asyncio.create_task(pipeline.invoke_non_stream(context(), [slow], {})) for _ in range(limit)]
        try:
            async with asyncio.timeout(3):
                for _ in busy:
                    await entered.get()
            ctx = context()
            if limit == 4:
                with pytest.raises(NoAvailableUpstream):
                    await asyncio.wait_for(pipeline.execute(ctx, [fast], {}), timeout=2)
                assert ctx.decision_trace[-1]["stage"] == "POOL"
                assert not ctx.attempts and served.empty()
                assert pipeline.settlement.finish.await_args.args[1] == "GATEWAY_ERROR"
                assert await pipeline.breaker.can_try("ch:fast")
                streamed = context(stream=True)
                frames = [frame async for frame in pipeline.invoke_stream(streamed, [fast], {})]
                assert b"[DONE]" in frames[-1]
                assert streamed.stream_status() == "GATEWAY_ERROR"
                assert await pipeline.breaker.can_try("ch:fast")
            else:
                # 首选已满，跳过它不消耗重试预算；慢连接仍未释放。
                status, _ = await asyncio.wait_for(pipeline.execute(ctx, [slow, fast], {}), timeout=2)
                assert status == 200 and not served.empty()
                assert ctx.final_channel_id == "fast"
                assert ctx.decision_trace[0]["stage"] == "CAPACITY"
                assert len(ctx.attempts) == 1 and entered.empty()
                with pytest.raises(NoAvailableUpstream):
                    await pipeline.execute(context(), [slow], {})
            assert all(not task.done() for task in busy)
            assert pipeline._inflight == {"slow": limit}
        finally:
            release.set()
            await asyncio.gather(*busy)
        assert not pipeline._inflight


async def test_cancel_and_close_release_channel_slots():
    entered = asyncio.Event()

    async def handle(request):
        if request.url.host == "blocked.test":
            entered.set()
            await asyncio.Event().wait()
        return httpx.Response(200, content=b'data: {"choices":[]}\n\ndata: [DONE]\n\n')

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client,
        fakeredis.aioredis.FakeRedis() as redis,
    ):
        pipeline = make_pipeline(client, redis, 1)
        slow = UpstreamTarget("https://blocked.test", "unused", "a", channel_id="shared")
        other = UpstreamTarget("https://stream.test", "unused", "b", channel_id="shared")
        task = asyncio.create_task(pipeline.invoke_non_stream(context(), [slow], {}))
        await asyncio.wait_for(entered.wait(), timeout=2)
        try:
            with pytest.raises(NoAvailableUpstream):
                await pipeline.execute(context(), [other], {})
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert not pipeline._inflight
        stream = pipeline.invoke_stream(context(stream=True), [other], {})
        assert b"choices" in await anext(stream)
        assert pipeline._inflight == {"shared": 1}
        await stream.aclose()
        assert not pipeline._inflight


def test_pool_settings_follow_configured_size():
    assert UpstreamSettings().channel_limit == 180
    assert UpstreamSettings(max_connections=4).channel_limit == 3
    assert UpstreamSettings(max_connections=1).channel_limit == 1
    assert UpstreamSettings(max_connections=8, max_concurrent_per_channel=2).channel_limit == 2


async def test_control_and_model_clients_are_independent(app_client):
    state = app_client.app.state.aigw
    assert state.pipeline.http_client is state.model_client
    assert state.http_client is not state.model_client


async def test_batched_feedback_checks_each_probe_owner_independently():
    async with fakeredis.aioredis.FakeRedis(decode_responses=True) as redis:
        breaker = CircuitBreaker(redis, BreakerConfig(failure_threshold=1))
        await redis.set(breaker._probe_key("ch:a"), "new-owner")
        await breaker.feedback(["ch:a", "cm:a"], "old-owner", success=False)
        assert await redis.get(breaker._probe_key("ch:a")) == "new-owner"
        assert await redis.get(breaker._open_key("ch:a")) is None
        assert await redis.get(breaker._open_key("cm:a")) is not None
        await breaker.feedback(["ch:a", "cm:a"], "new-owner", success=True)
        assert await breaker.can_try("ch:a")
        assert not await breaker.can_try("cm:a")
