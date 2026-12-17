"""预警体系路由：预警对象 CRUD + 测试发送；预警日志查询。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from lunz.ucs.fastapi import CurrentUser
from psycopg import AsyncConnection
from pydantic import BaseModel, Field

from app.api.deps import db_conn, get_state, require_widget
from app.api.schemas.common import Count, Page
from app.services import alerts_service

router = APIRouter()


class SenderCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    target: str = Field(min_length=1, max_length=500)
    is_enabled: bool = True
    remark: str | None = Field(default=None, max_length=500)


class SenderUpdate(BaseModel):
    version: int
    name: str | None = Field(default=None, max_length=64)
    target: str | None = Field(default=None, max_length=500)
    is_enabled: bool | None = None
    remark: str | None = Field(default=None, max_length=500)


class StatusBody(BaseModel):
    version: int


@router.get("/alert-senders", response_model=Page[dict])
async def list_senders(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=200),
    keyword: str = "",
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("alert-sender:view")),
):
    rows = await alerts_service.list_senders(conn, page=page, size=size, keyword=keyword)
    return {"page": page, "size": size, "items": rows}


@router.get("/alert-senders/count", response_model=Count)
async def count_senders(
    keyword: str = "",
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("alert-sender:view")),
):
    return {"total": await alerts_service.count_senders(conn, keyword=keyword)}


@router.post("/alert-senders", status_code=201)
async def create_sender(
    body: SenderCreate,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("alert-sender:edit")),
):
    return await alerts_service.create_sender(
        conn,
        values=body.model_dump(),
        operator_id=user.staff_id,
        request_id=request.headers.get("x-request-id", ""),
    )


@router.put("/alert-senders/{sender_id}")
async def update_sender(
    sender_id: str,
    body: SenderUpdate,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("alert-sender:edit")),
):
    changes = body.model_dump(exclude={"version"}, exclude_unset=True)
    return await alerts_service.update_sender(
        conn,
        sender_id,
        version=body.version,
        changes=changes,
        operator_id=user.staff_id,
        request_id=request.headers.get("x-request-id", ""),
    )


@router.delete("/alert-senders/{sender_id}", status_code=204)
async def delete_sender(
    sender_id: str,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("alert-sender:edit")),
):
    await alerts_service.delete_sender(
        conn,
        sender_id,
        operator_id=user.staff_id,
        request_id=request.headers.get("x-request-id", ""),
    )


@router.post("/alert-senders/{sender_id}/test")
async def test_send(
    sender_id: str,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("alert-sender:edit")),
):
    """测试发送：验证群机器人通道。结果同步返回，且留痕 TEST_SEND 日志。"""
    state = get_state(request)
    return await alerts_service.test_send(
        conn, state.http_client, sender_id, operator_name=user.identity.display_name or user.identity.username or ""
    )


@router.get("/alert-logs", response_model=Page[dict])
async def list_alert_logs(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=200),
    alert_type: str = "",
    status: str = "",
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("alert-log:view")),
):
    rows = await alerts_service.list_send_logs(conn, page=page, size=size, alert_type=alert_type, status=status)
    return {"page": page, "size": size, "items": rows}


@router.get("/alert-logs/count", response_model=Count)
async def count_alert_logs(
    alert_type: str = "",
    status: str = "",
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("alert-log:view")),
):
    return {"total": await alerts_service.count_send_logs(conn, alert_type=alert_type, status=status)}


class AlertRuleCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    metric: str = Field(
        pattern="^(LIMIT_HIT|COST_LIMIT_HIT|CIRCUIT_HIT|UPSTREAM_ERROR_RATE|UPSTREAM_TIMEOUT_RATE|ALERT_RULE_HIT)$"
    )
    scope: str = Field(default="GLOBAL", pattern="^(GLOBAL|ALIAS|CHANNEL|SYSTEM)$")
    target: str | None = Field(default=None, max_length=64)
    window_minutes: int = Field(default=10)
    threshold: float = Field(gt=0)
    cooldown_minutes: int = Field(default=30, ge=5, le=1440)
    sender_ids: list[str] = Field(min_length=1)
    is_enabled: bool = True
    remark: str | None = Field(default=None, max_length=500)


class AlertRuleUpdate(BaseModel):
    version: int
    name: str | None = Field(default=None, max_length=64)
    metric: str | None = Field(
        default=None,
        pattern="^(LIMIT_HIT|COST_LIMIT_HIT|CIRCUIT_HIT|UPSTREAM_ERROR_RATE|UPSTREAM_TIMEOUT_RATE|ALERT_RULE_HIT)$",
    )
    scope: str | None = Field(default=None, pattern="^(GLOBAL|ALIAS|CHANNEL|SYSTEM)$")
    target: str | None = Field(default=None, max_length=64)
    window_minutes: int | None = Field(default=None)
    threshold: float | None = Field(default=None, gt=0)
    cooldown_minutes: int | None = Field(default=None, ge=5, le=1440)
    sender_ids: list[str] | None = Field(default=None, min_length=1)
    is_enabled: bool | None = None
    remark: str | None = Field(default=None, max_length=500)


@router.get("/alert-rules", response_model=Page[dict])
async def list_rules(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=200),
    keyword: str = "",
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("alert-rule:view")),
):
    rows = await alerts_service.list_rules(conn, page=page, size=size, keyword=keyword)
    return {"page": page, "size": size, "items": rows}


@router.get("/alert-rules/count", response_model=Count)
async def count_rules(
    keyword: str = "",
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("alert-rule:view")),
):
    return {"total": await alerts_service.count_rules(conn, keyword=keyword)}


@router.post("/alert-rules", status_code=201, response_model=dict)
async def create_rule(
    body: AlertRuleCreate,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("alert-rule:edit")),
):
    return await alerts_service.create_rule(
        conn,
        values=body.model_dump(),
        operator_id=user.staff_id,
        request_id=request.headers.get("x-request-id", ""),
    )


@router.get("/alert-rules/{rule_id}", response_model=dict)
async def get_rule(
    rule_id: str,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("alert-rule:view")),
):
    return await alerts_service.get_rule(conn, rule_id)


@router.put("/alert-rules/{rule_id}", response_model=dict)
async def update_rule(
    rule_id: str,
    body: AlertRuleUpdate,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("alert-rule:edit")),
):
    return await alerts_service.update_rule(
        conn,
        rule_id,
        version=body.version,
        changes=body.model_dump(exclude={"version"}, exclude_unset=True),
        operator_id=user.staff_id,
        request_id=request.headers.get("x-request-id", ""),
    )


@router.delete("/alert-rules/{rule_id}", status_code=204)
async def delete_rule(
    rule_id: str,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("alert-rule:edit")),
):
    await alerts_service.delete_rule(
        conn, rule_id, operator_id=user.staff_id, request_id=request.headers.get("x-request-id", "")
    )
