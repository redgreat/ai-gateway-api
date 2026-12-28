"""一次逻辑调用只补记一次用量、只入队一条日志。"""

import asyncio
from unittest.mock import ANY, AsyncMock, Mock

import httpx
import pytest
from starlette.types import Message

from app.api.routes.invoke import GatewayStreamResponse
from app.domain.enums import Endpoint
from app.gateway.context import CallContext
from app.gateway.executor import UpstreamTarget
from app.gateway.key_auth import KeyIdentity
from app.gateway.pipeline import GatewayPipeline
from app.gateway.settlement import Settlement
from app.gateway.sink import LogSink
from app.gateway.source_fields import extract_source_fields
from app.main import AppState, shutdown_components
from app.runtime.snapshot import SnapshotStore


@pytest.fixture
def ctx() -> CallContext:
    return CallContext(
        request_id="test",
        identity=KeyIdentity("id", "prefix", "SYSTEM", "MODEL", None),
        source=extract_source_fields({}),
        endpoint=Endpoint.CHAT_COMPLETIONS,
        alias="demo",
        is_stream=False,
        client_ip=None,
        snapshot=SnapshotStore(master_key=b"").current,
    )


async def test_cancelled_waiter_does_not_cancel_or_repeat_settlement(ctx: CallContext) -> None:
    entered, release = asyncio.Event(), asyncio.Event()

    async def record(*args, **kwargs) -> None:
        entered.set()
        await release.wait()

    limiter = AsyncMock(prefix="test:")
    sink = LogSink(Mock(), limiter)
    sink.enqueue = Mock()
    limiter.record_post_usage.side_effect = record
    settlement = Settlement(limiter, sink)
    ctx.usage = {"prompt_tokens": 7, "total_tokens": 7}
    waiter = asyncio.create_task(settlement.finish(ctx, "SUCCESS"))
    await asyncio.wait_for(entered.wait(), timeout=2)
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    state = AppState()
    state.pipeline = Mock(settlement=settlement)
    state.sink = sink
    sink.stop = AsyncMock()
    shutdown = asyncio.create_task(shutdown_components(state))
    await asyncio.sleep(0)
    sink.stop.assert_not_awaited()
    release.set()
    await asyncio.wait_for(shutdown, timeout=2)
    sink.stop.assert_awaited_once()
    sink.enqueue.assert_called_once()
    await settlement.finish(ctx, "CLIENT_ABORTED")
    limiter.record_post_usage.assert_awaited_once_with(ctx.limit_rules, tokens=7, cost=0, event_id=ANY, occurred_at=ANY)
    sink.enqueue.assert_called_once()
    assert sink.enqueue.call_args.args[0].row["status"] == "SUCCESS"


async def test_usage_write_failure_preserves_log(ctx: CallContext) -> None:
    limiter = AsyncMock(prefix="test:")
    sink = LogSink(Mock(), limiter)
    sink.enqueue = Mock()
    limiter.record_post_usage.side_effect = ConnectionError()
    ctx.usage = {"prompt_tokens": 3, "total_tokens": 3}
    await Settlement(limiter, sink).finish(ctx, "SUCCESS")
    sink.enqueue.assert_called_once()
    assert sink.enqueue.call_args.args[0].row["total_tokens"] == 3
    trace = sink.enqueue.call_args.args[0].row["ext"]["decision_trace"]
    assert {"stage": "USAGE", "result": "ERROR"} in trace


def make_pipeline(client: httpx.AsyncClient, limiter: AsyncMock, sink: LogSink) -> GatewayPipeline:
    return GatewayPipeline(snapshot=Mock(), limiter=limiter, breaker=Mock(), sink=sink, http_client=client, pepper="")


async def test_failover_settles_only_final_result(ctx: CallContext) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.host == "first.test":
            return httpx.Response(503, json={"error": {"message": "busy"}})
        return httpx.Response(200, json={"usage": {"prompt_tokens": 4, "completion_tokens": 2, "total_tokens": 6}})

    limiter = AsyncMock(prefix="test:")
    sink = LogSink(Mock(), limiter)
    sink.enqueue = Mock()
    ctx.ext_fields = {"decision_trace": "spoofed"}
    targets = [UpstreamTarget(f"https://{host}.test", "unused", host) for host in ("first", "second")]
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        status, _ = await make_pipeline(client, limiter, sink).execute(ctx, targets, {})
    assert status == 200
    limiter.record_post_usage.assert_awaited_once_with(ctx.limit_rules, tokens=6, cost=0, event_id=ANY, occurred_at=ANY)
    sink.enqueue.assert_called_once()
    log = sink.enqueue.call_args.args[0].row
    assert log["status"] == "SUCCESS"
    assert log["ext"]["decision_trace"][0] == {"stage": "RESULT", "result": "SUCCESS", "count": 2}
    assert [attempt["status"] for attempt in log["attempts"]] == ["FAILED", "SUCCESS"]


async def test_disconnect_on_body_closes_stream_before_settlement(ctx: CallContext) -> None:
    async def send(message: Message) -> None:
        if message["type"] == "http.response.body":
            raise OSError("disconnected")

    data = b'data: {"choices":[{"delta":{"content":"hello"}}]}\n\ndata: [DONE]\n\n'
    ctx.is_stream = True
    limiter = AsyncMock(prefix="test:")
    sink = LogSink(Mock(), limiter)
    sink.enqueue = Mock()
    target = UpstreamTarget("https://example.test", "unused", "model")
    transport = httpx.MockTransport(lambda _: httpx.Response(200, content=data))
    async with httpx.AsyncClient(transport=transport) as client:
        pipeline = make_pipeline(client, limiter, sink)
        response = GatewayStreamResponse(pipeline.invoke_stream(ctx, [target], {}), pipeline, ctx)
        with pytest.raises(OSError, match="disconnected"):
            await response.stream_response(send)
    sink.enqueue.assert_called_once()
    log = sink.enqueue.call_args.args[0].row
    assert log["status"] == "CLIENT_ABORTED"
    assert log["usage_source"] == "ESTIMATED"
    assert log["total_tokens"] > 0
    limiter.record_post_usage.assert_awaited_once()
