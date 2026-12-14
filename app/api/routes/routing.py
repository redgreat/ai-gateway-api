"""路由策略路由：限额规则 + 立即关停。"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from lunz.ucs.fastapi import CurrentUser
from psycopg import AsyncConnection
from pydantic import BaseModel, Field

from app.api.deps import db_conn, require_widget
from app.domain.enums import KillLayer, RuleAction, RuleLayer, RuleMetric, WindowUnit
from app.services import routing_service

router = APIRouter()


class RuleCreate(BaseModel):
    layer: RuleLayer
    target: dict[str, Any]
    metric: RuleMetric
    window_unit: WindowUnit
    threshold: Decimal = Field(gt=0)
    action: RuleAction = RuleAction.REJECT
    remark: str | None = Field(default=None, max_length=500)


class RuleUpdate(BaseModel):
    version: int
    threshold: Decimal | None = Field(default=None, gt=0)
    action: RuleAction | None = None
    is_enabled: bool | None = None
    remark: str | None = Field(default=None, max_length=500)


class KillCreate(BaseModel):
    layer: KillLayer
    target: dict[str, Any]
    reason: str = Field(min_length=1, max_length=500)
    expires_at: datetime | None = None


@router.get("/routing-rules")
async def list_rules(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=200),
    layer: str = "",
    target_key: str = "",
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("routing:view")),
):
    rows, total = await routing_service.list_rules(conn, page=page, size=size, layer=layer, target_key=target_key)
    return {"total": total, "page": page, "size": size, "items": rows}


@router.post("/routing-rules", status_code=201)
async def create_rule(
    body: RuleCreate,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("routing:edit")),
):
    values = body.model_dump()
    return await routing_service.create_rule(
        conn, values=values, operator_id=user.staff_id, request_id=request.headers.get("x-request-id", "")
    )


@router.put("/routing-rules/{rule_id}")
async def update_rule(
    rule_id: str,
    body: RuleUpdate,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("routing:edit")),
):
    changes = body.model_dump(exclude={"version"}, exclude_unset=True)
    return await routing_service.update_rule(
        conn,
        rule_id,
        version=body.version,
        changes=changes,
        operator_id=user.staff_id,
        request_id=request.headers.get("x-request-id", ""),
    )


@router.delete("/routing-rules/{rule_id}", status_code=204)
async def delete_rule(
    rule_id: str,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("routing:edit")),
):
    await routing_service.delete_rule(
        conn, rule_id, operator_id=user.staff_id, request_id=request.headers.get("x-request-id", "")
    )


# ---- 关停 ----


@router.get("/routing-kills")
async def list_kills(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=200),
    status: str = "",
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("routing:view")),
):
    rows, total = await routing_service.list_kills(conn, page=page, size=size, status=status)
    return {"total": total, "page": page, "size": size, "items": rows}


@router.post("/routing-kills", status_code=201)
async def create_kill(
    body: KillCreate,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("routing:kill")),
):
    return await routing_service.create_kill(
        conn, values=body.model_dump(), operator_id=user.staff_id, request_id=request.headers.get("x-request-id", "")
    )


@router.post("/routing-kills/{kill_id}/lift")
async def lift_kill(
    kill_id: str,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("routing:kill")),
):
    return await routing_service.lift_kill(
        conn, kill_id, operator_id=user.staff_id, request_id=request.headers.get("x-request-id", "")
    )
