from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app.domain.enums import Endpoint
from app.gateway.executor import UpstreamTarget
from app.gateway.pipeline import GatewayPipeline


@pytest.mark.asyncio
async def test_usage_is_finalized_when_client_receives_done() -> None:
    def upstream(request: httpx.Request) -> httpx.Response:
        assert b'"include_usage":true' in request.content
        return httpx.Response(
            200,
            content=(
                'data: {"choices":[{"delta":{"content":"Hello"}}]}\n\n'
                'data: {"choices":[],"usage":{"prompt_tokens":8,"completion_tokens":4,"total_tokens":12}}\n\n'
                "data: [DONE]\n\n"
            ),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
        pipeline = GatewayPipeline.__new__(GatewayPipeline)
        pipeline.http_client = client
        pipeline.max_retries = 0
        pipeline._record_success = AsyncMock()
        ctx = SimpleNamespace(endpoint=Endpoint.CHAT_COMPLETIONS, attempts=[], usage={}, ttft_ms=None)
        stream = pipeline.invoke_stream(ctx, [UpstreamTarget("https://example.test", "unused", "model")], {})
        async for chunk in stream:
            if chunk == b"data: [DONE]\n\n":
                break
        else:
            pytest.fail("Missing terminal SSE frame")
        await stream.aclose()

    assert ctx.usage["total_tokens"] == 12
    assert ctx.usage_source == "UPSTREAM"
    assert ctx.ttft_ms is not None
    assert ctx.attempts[-1]["status"] == "SUCCESS"
