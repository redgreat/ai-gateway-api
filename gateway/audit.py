import json
from asyncio import to_thread
from time import monotonic
from uuid import uuid4

from fastapi import Request
from fastapi.responses import JSONResponse

from .metering import price_event
from .model_keys import authenticate


class Audit:
    """Settle usage before completing the response, including streams and disconnects."""

    def __init__(self, app, store, key):
        self.app = app
        self.store = store
        self.key = key

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].endswith("/v1/chat/completions"):
            return await self.app(scope, receive, send)
        start = monotonic()
        event = scope.setdefault("state", {})["event"] = {"request_id": uuid4().hex, "status": 500}
        recorded = False

        async def record():
            nonlocal recorded
            if recorded:
                return
            recorded = True
            event["elapsed_ms"] = round((monotonic() - start) * 1000)
            if "route_version" in event:
                price_event(event)
                await to_thread(self.store.record, event)

        async def send_response(message):
            if message["type"] == "http.response.start":
                event["status"] = message["status"]
                message["headers"].append((b"x-request-id", event["request_id"].encode()))
            elif message["type"] == "http.response.body" and not message.get("more_body", False):
                await record()
            await send(message)

        try:
            fingerprint = await to_thread(authenticate, self.store, self.key, Request(scope))
            if not fingerprint:
                response = JSONResponse({"error": {"code": "INVALID_KEY", "message": "INVALID_KEY"}}, 401)
                return await response(scope, receive, send_response)
            event["key_fingerprint"] = fingerprint
            await self.app(scope, receive, send_response)
        finally:
            try:
                await record()
            finally:
                print(json.dumps(event), flush=True)
