"""认证路由：/api/v1/user/login、refreshToken、menus——转发 UCS。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from lunz.core.errors import Unauthenticated
from lunz.ucs.client import UcsClient
from psycopg import AsyncConnection
from pydantic import BaseModel, Field

from app.api.deps import db_conn, get_settings, get_state
from app.api.schemas.auth import LoginResult, TokenPair
from app.config import Settings
from app.services import auth_service

router = APIRouter()


class LoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class RefreshBody(BaseModel):
    refresh_token: str = Field(min_length=1)


def build_ucs_client(settings: Settings, http_client: Any) -> UcsClient:
    return UcsClient(
        http_client,
        token_endpoint=settings.ucs.token_url,
        menus_url=settings.ucs.menus_url,
        client_id=settings.ucs.client_id,
        client_secret=settings.ucs.client_secret,
        scopes=settings.ucs.scopes,
    )


@router.post("/login", response_model=LoginResult)
async def login(body: LoginBody, request: Request, conn: AsyncConnection = Depends(db_conn)):
    settings = get_settings()
    state = get_state(request)
    ucs = build_ucs_client(settings, state.http_client)
    async with conn.transaction():
        result = await auth_service.login(conn, ucs, username=body.username, password=body.password, redis=state.redis)
    return result


@router.post("/refreshToken", response_model=TokenPair)
async def refresh_token(body: RefreshBody, request: Request):
    settings = get_settings()
    state = get_state(request)
    ucs = build_ucs_client(settings, state.http_client)
    return await auth_service.refresh(ucs, refresh_token=body.refresh_token)


@router.get("/menus")
async def menus(request: Request):
    authorization = request.headers.get("Authorization", "")
    if not authorization:
        raise Unauthenticated("缺少 Authorization 头")
    settings = get_settings()
    state = get_state(request)
    ucs = build_ucs_client(settings, state.http_client)
    status, body = await auth_service.menus(ucs, authorization=authorization)
    return body if body is not None else {"status": status, "data": []}
