import json
import os
from asyncio import to_thread
from contextlib import asynccontextmanager
from hashlib import sha256
from hmac import compare_digest

import httpx
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from .audit import Audit
from .billing import billing_router
from .channels import load_channels
from .contracts import MODEL_ALIAS, Chat, source
from .model_keys import key_router
from .policy import policy_router
from .relay import forward
from .storage import Store


def create_app(transport=None):
    key = os.getenv("GATEWAY_KEY")
    admin = os.getenv("GATEWAY_ADMIN_KEY")
    channels = load_channels(key, admin)
    failover = os.getenv("GATEWAY_FAILOVER", "0")
    if failover not in {"0", "1"} or (failover == "1" and len(channels) < 2):
        raise ValueError("GATEWAY_FAILOVER requires 0 or 1 and a backup when enabled")

    def candidates(name):
        yield name, channels[name]
        if failover == "1":
            yield from ((other, c) for other, c in channels.items() if other != name)

    def config_id(name):
        if failover == "0":
            return channels[name].config_id
        chain = ":".join(c.config_id for _, c in candidates(name))
        return sha256(chain.encode()).hexdigest()

    store = Store(os.getenv("GATEWAY_DB", "gateway.sqlite3"))
    store.publish("primary", config_id("primary"), initialize=True)

    @asynccontextmanager
    async def lifespan(app):
        async with httpx.AsyncClient(transport=transport, timeout=30, trust_env=False) as client:
            app.state.client = client
            yield

    app = FastAPI(lifespan=lifespan)

    @app.exception_handler(HTTPException)
    async def error(request, exc):
        if hasattr(request.state, "event"):
            request.state.event["error"] = exc.detail
        return JSONResponse(
            {"error": {"code": exc.detail, "message": exc.detail}}, exc.status_code, headers=exc.headers
        )

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return await error(request, HTTPException(400, "INVALID_REQUEST"))

    app.add_middleware(Audit, store=store, key=key)

    def require_admin(request: Request):
        values = request.headers.getlist("authorization")
        if (
            not admin
            or len(values) != 1
            or not compare_digest(values[0].encode(), f"Bearer {admin}".encode())
        ):
            raise HTTPException(401, "INVALID_ADMIN_KEY")

    management = APIRouter(prefix="/admin", dependencies=[Depends(require_admin)])

    @management.get("/routes")
    async def routes():
        return {
            "channels": list(channels),
            "history": await to_thread(store.history),
            "failover": failover == "1",
            "health": {name: c.circuit.status() for name, c in channels.items()},
        }

    @management.post("/routes/{channel}")
    def publish(channel: str):
        if channel not in channels:
            raise HTTPException(404, "CHANNEL_NOT_FOUND")
        version = store.publish(channel, config_id(channel))
        return {"version": version, "channel": channel}

    @management.post("/rollback/{version}")
    def rollback(version: int):
        target = next((row for row in store.history() if row["version"] == version), None)
        if not target:
            raise HTTPException(404, "VERSION_NOT_FOUND")
        channel = channels.get(target["channel"])
        if not channel or config_id(target["channel"]) != target["config_id"]:
            raise HTTPException(409, "CHANNEL_CONFIG_CHANGED")
        return publish(target["channel"])

    @management.get("/usage")
    def usage(
        system: str | None = None,
        module: str | None = None,
        user: str | None = None,
        limit: int = Query(50, ge=1, le=500),
        fingerprint: str | None = None,
        request_id: str | None = None,
        trace_id: str | None = None,
    ):
        return store.usage(system, module, user, limit, fingerprint, request_id=request_id, trace_id=trace_id)

    @management.get("/costs")
    def costs(
        system: str | None = None,
        module: str | None = None,
        user: str | None = None,
        fingerprint: str | None = None,
    ):
        return store.usage(system, module, user, None, fingerprint)

    management.include_router(key_router(store))
    management.include_router(billing_router(store))
    management.include_router(policy_router(store))

    if admin:
        app.include_router(management)

    @app.get("/healthz")
    async def health():
        return {"status": "ok"}

    @app.post("/v1/chat/completions")
    async def chat(body: Chat, request: Request):
        event = request.state.event
        event.update(source(request))
        trace = event.pop("trace-id")
        event["trace_id"] = trace or event["request_id"]
        if body.model != MODEL_ALIAS:
            raise HTTPException(404, "MODEL_NOT_FOUND")
        if body.stream_options is not None and not body.stream:
            raise HTTPException(400, "STREAM_REQUIRED")
        route = (await to_thread(store.history, 1))[0]
        name = route["channel"]
        if name not in channels or config_id(name) != route["config_id"]:
            raise HTTPException(503, "ROUTE_REPUBLISH_REQUIRED")
        event["model"] = MODEL_ALIAS
        digest = None
        if trace:
            context = [event["system"], event["module"], event["user"], body.model_dump()]
            digest = sha256(json.dumps(context, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        duplicate = await to_thread(store.admit, event, digest)
        if duplicate:
            code, original = duplicate
            event["duplicate_of"] = original
            raise HTTPException(409, code, headers={"X-Original-Request-ID": original})
        event["route_version"] = route["version"]
        return await forward(app.state.client, candidates(name), body, event)

    return app
