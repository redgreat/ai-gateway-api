import json
import re
from time import monotonic

import httpx
from fastapi import HTTPException
from fastapi.responses import JSONResponse, StreamingResponse

from .metering import remember_usage


class Attempt:
    def __init__(self, event, name, channel, generation):
        self.event = event
        self.circuit = channel.circuit
        self.generation = generation
        self.start = monotonic()
        self.detail = {"channel": name, "deployment": channel.model, "route_version": event["route_version"]}
        event["attempts"].append(self.detail)
        event.update(self.detail, rates=channel.rates.snapshot() if channel.rates else None)

    def finish(self, outcome, healthy):
        self.detail.update(outcome=outcome, elapsed_ms=round((monotonic() - self.start) * 1000))
        self.circuit.finish(self.generation, healthy)

    def identify(self, value):
        if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_.:-]{1,160}", value):
            self.detail.setdefault("upstream_request_id", value)


async def frames(response, body, attempt):
    event = attempt.event
    if response.headers.get("content-type", "").partition(";")[0].strip().lower() != "text/event-stream":
        raise ValueError("Expected SSE")
    lines = []
    started = False
    async for line in response.aiter_lines():
        if line:
            if line.startswith("data:"):
                lines.append(line[5:].removeprefix(" "))
            continue
        if not lines:
            continue
        payload = "\n".join(lines)
        lines.clear()
        if payload.strip() == "[DONE]" and started:
            yield None
            return
        chunk = json.loads(payload)
        choices = chunk["choices"]
        attempt.identify(chunk.get("id"))
        if not isinstance(choices, list) or "error" in chunk:
            raise ValueError("Invalid stream chunk")
        if choices:
            if not isinstance(choices[0]["delta"], dict):
                raise ValueError("Invalid delta")
        elif not started or not isinstance(chunk.get("usage"), dict):
            raise ValueError("Unexpected empty choices")
        usage = chunk.get("usage")
        if not body.stream_options or not body.stream_options.include_usage:
            if not choices:
                remember_usage(event, usage)
                continue
            chunk.pop("usage", None)
        chunk["model"] = body.model
        encoded = json.dumps(chunk, allow_nan=False)
        remember_usage(event, usage)
        started = True
        yield f"data: {encoded}\n\n"
    raise ValueError("Missing stream terminator")


UPSTREAM_ERRORS = (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError)


class Relay(StreamingResponse):
    """Own the open HTTP response until the downstream stream ends or disconnects."""

    def __init__(self, response, attempt, chunks, first):
        self.upstream = response
        self.attempt = attempt
        super().__init__(
            self.relay(chunks, first),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    async def relay(self, chunks, chunk):
        event = self.attempt.event
        try:
            while chunk is not None:
                yield chunk
                chunk = await anext(chunks)
        except UPSTREAM_ERRORS:
            event["interrupted"] = True
            self.attempt.finish("interrupted", False)
            yield 'data: {"error":{"code":"UPSTREAM_INTERRUPTED","message":"Upstream stream interrupted"}}\n\n'
            return
        self.attempt.finish("completed", True)
        yield "data: [DONE]\n\n"

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            if "outcome" not in self.attempt.detail:
                self.attempt.event["interrupted"] = True
                self.attempt.finish("client_disconnected", None)
            await self.upstream.aclose()


async def forward(client, candidates, body, event):
    event.update(attempts=[], metering="pending", stream=body.stream)
    failure = HTTPException(503, "NO_AVAILABLE_CHANNEL")
    for name, channel in candidates:
        generation = channel.circuit.acquire()
        if generation is None:
            continue
        attempt = Attempt(event, name, channel, generation)
        response = None
        handed_off = False
        try:
            payload = body.model_dump(exclude_none=True) | {"model": channel.model}
            if body.stream:
                payload["stream_options"] = {"include_usage": True}
            request = httpx.Request(
                "POST", channel.url, json=payload, headers={"Authorization": f"Bearer {channel.secret}"}
            )
            response = await client.send(request, stream=True)
            attempt.detail["upstream_status"] = response.status_code
            attempt.identify(response.headers.get("x-request-id"))
            response.raise_for_status()
            if body.stream:
                chunks = frames(response, body, attempt)
                first = await anext(chunks)
                relay = Relay(response, attempt, chunks, first)
                handed_off = True
                return relay

            await response.aread()
            data = response.json()
            if "error" in data or not isinstance(data["choices"][0]["message"]["content"], str):
                raise ValueError("Invalid chat response")
            data["model"] = body.model
            attempt.identify(data.get("id"))
            result = JSONResponse(data)
            remember_usage(event, data.get("usage"))
            attempt.finish("completed", True)
            return result
        except UPSTREAM_ERRORS as exc:
            if isinstance(exc, httpx.HTTPStatusError):
                status = exc.response.status_code
                if status < 500 and status not in (408, 429):
                    attempt.finish("rejected", None)
                    raise HTTPException(502, "UPSTREAM_REJECTED") from None
            timeout = isinstance(exc, httpx.TimeoutException)
            attempt.finish("timeout" if timeout else "failed", False)
            failure = (
                HTTPException(504, "UPSTREAM_TIMEOUT") if timeout else HTTPException(502, "UPSTREAM_ERROR")
            )
        finally:
            if not handed_off:
                if "outcome" not in attempt.detail:
                    attempt.finish("cancelled", None)
                if response is not None:
                    await response.aclose()
    raise failure
