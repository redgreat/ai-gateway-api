import json
from datetime import UTC, datetime
from hashlib import sha256
from hmac import compare_digest
from ipaddress import ip_address, ip_network
from secrets import token_urlsafe
from time import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, IPvAnyNetwork

from .storage import Store


class KeySpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expires_at: AwareDatetime | None
    allowed_ips: list[IPvAnyNetwork] = Field(default_factory=list, max_length=64)


def authenticate(store: Store, legacy: str | None, request: Request) -> str | None:
    headers = request.headers.getlist("authorization")
    if len(headers) != 1:
        return None
    scheme, _, value = headers[0].partition(" ")
    if scheme.lower() != "bearer" or not value:
        return None
    digest = sha256(value.encode()).hexdigest()
    if legacy and compare_digest(legacy.encode(), value.encode()):
        return digest[:16]
    key = store.active_key(digest)
    if not key:
        return None
    networks = json.loads(key["allowed_ips"])
    if networks:
        try:
            peer = ip_address(request.client.host) if request.client else None
        except ValueError:
            return None
        if peer is None or not any(peer in ip_network(net) for net in networks):
            return None
    return key["fingerprint"]


def key_router(store: Store):
    router = APIRouter(prefix="/keys")

    def issue(expires_at=None, networks=None, rotate=None):
        secret = "gw_" + token_urlsafe(32)
        fingerprint = store.issue(
            sha256(secret.encode()).hexdigest(), expires_at, json.dumps(networks or []), rotate=rotate
        )
        if not fingerprint:
            raise HTTPException(409, "KEY_NOT_ACTIVE")
        return JSONResponse(
            {"fingerprint": fingerprint, "key": secret},
            status_code=201,
            headers={"Cache-Control": "no-store"},
        )

    @router.post("")
    def create(spec: KeySpec):
        expiry = spec.expires_at.timestamp() if spec.expires_at else None
        if expiry is not None and expiry <= time():
            raise HTTPException(400, "INVALID_EXPIRY")
        return issue(expiry, [str(net) for net in spec.allowed_ips])

    @router.post("/{fingerprint}/rotate")
    def rotate(fingerprint: str):
        return issue(rotate=fingerprint)

    @router.post("/{fingerprint}/revoke")
    def revoke(fingerprint: str):
        if not store.revoke(fingerprint):
            raise HTTPException(404, "ACTIVE_KEY_NOT_FOUND")
        return {"revoked": True}

    @router.get("")
    def listing():
        rows = store.model_keys()
        now = time()
        for row in rows:
            expiry = row["expires_at"]
            row["status"] = "active"
            if row["revoked_at"] is not None:
                row["status"] = "revoked"
            elif expiry is not None and expiry <= now:
                row["status"] = "expired"
            row["expiring_soon"] = (
                row["status"] == "active" and expiry is not None and expiry <= now + 14 * 86400
            )
            row["allowed_ips"] = json.loads(row["allowed_ips"])
            for field in ("created_at", "expires_at", "revoked_at"):
                if row[field] is not None:
                    row[field] = datetime.fromtimestamp(row[field], UTC)
        return rows

    return router
