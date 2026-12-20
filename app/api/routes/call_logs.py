"""模型调用日志查询路由：offset 分页 + 总数懒查 + 同条件导出。"""

from __future__ import annotations

import csv
import io
from datetime import datetime
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response, StreamingResponse
from lunz.core.errors import NotFound
from lunz.files.storage import StorageError
from lunz.ucs.fastapi import CurrentUser
from psycopg import AsyncConnection

from app.api.deps import db_conn, get_state, require_widget
from app.api.schemas.call_logs import ArchiveManifest, CallLog
from app.api.schemas.common import Count, Page
from app.repositories import admin_logs_repo, call_logs_repo
from app.services import archive_service

router = APIRouter()


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes")
    return bool(value)


async def _maybe_restore(request: Request, conn: Any, *, time_from: datetime | None, time_to: datetime | None) -> None:
    """按查询时间范围自动恢复 OSS 归档段；开关从快照读，不查 sys_settings。"""
    state = get_state(request)
    snap = getattr(state, "snapshot", None)
    if snap is None or not getattr(snap, "loaded", False):
        return
    enabled = _as_bool(snap.setting("archive.enabled", False))
    auto_restore = _as_bool(snap.setting("archive.auto_restore", True))
    if not enabled or not auto_restore:
        return
    await archive_service.ensure_restored_for_window(
        conn,
        state.oss_storage,
        time_from=time_from,
        time_to=time_to,
        enabled=enabled,
        auto_restore=auto_restore,
    )


def _log_filters(
    system_code: str = "",
    module: str = "",
    user_login: str = "",
    api_key_id: str = "",
    alias: str = "",
    status: str = "",
    request_id: str = "",
    trace_id: str = "",
    channel_id: str = "",
    cost_status: str = "",
    usage_source: str = "",
    time_from: datetime | None = None,
    time_to: datetime | None = None,
) -> dict[str, Any]:
    return {
        "system_code": system_code,
        "module": module,
        "user_login": user_login,
        "api_key_id": api_key_id,
        "alias": alias,
        "status": status,
        "request_id": request_id,
        "trace_id": trace_id,
        "channel_id": channel_id,
        "cost_status": cost_status,
        "usage_source": usage_source,
        "time_from": time_from,
        "time_to": time_to,
    }


@router.get("", response_model=Page[CallLog])
async def query_logs(
    request: Request,
    page: int = Query(1, ge=1),
    size: int = Query(10, ge=1, le=200),
    system_code: str = "",
    module: str = "",
    user_login: str = "",
    api_key_id: str = "",
    alias: str = "",
    status: str = "",
    request_id: str = "",
    trace_id: str = "",
    channel_id: str = "",
    cost_status: str = Query("", pattern="^(PRICED|NO_POLICY|NO_USAGE|PENDING_REVIEW)?$"),
    usage_source: str = Query("", pattern="^(UPSTREAM|ESTIMATED|MISSING)?$"),
    time_from: datetime | None = None,
    time_to: datetime | None = None,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("log:view")),
):
    # offset 分页，与其他列表页统一。大表不带 count——总数走 /count 懒查
    filters = _log_filters(
        system_code=system_code,
        module=module,
        user_login=user_login,
        api_key_id=api_key_id,
        alias=alias,
        status=status,
        request_id=request_id,
        trace_id=trace_id,
        channel_id=channel_id,
        cost_status=cost_status,
        usage_source=usage_source,
        time_from=time_from,
        time_to=time_to,
    )
    await _maybe_restore(request, conn, time_from=time_from, time_to=time_to)
    rows = await call_logs_repo.query_logs(conn, offset=(page - 1) * size, limit=size, **filters)
    return {"page": page, "size": size, "items": rows}


@router.get("/count", response_model=Count)
async def count_logs(
    request: Request,
    system_code: str = "",
    module: str = "",
    user_login: str = "",
    api_key_id: str = "",
    alias: str = "",
    status: str = "",
    request_id: str = "",
    trace_id: str = "",
    channel_id: str = "",
    cost_status: str = Query("", pattern="^(PRICED|NO_POLICY|NO_USAGE|PENDING_REVIEW)?$"),
    usage_source: str = Query("", pattern="^(UPSTREAM|ESTIMATED|MISSING)?$"),
    time_from: datetime | None = None,
    time_to: datetime | None = None,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("log:view")),
):
    # 日志大表 count 昂贵，懒查：前端翻页交互或点总数按钮时才调
    filters = _log_filters(
        system_code=system_code,
        module=module,
        user_login=user_login,
        api_key_id=api_key_id,
        alias=alias,
        status=status,
        request_id=request_id,
        trace_id=trace_id,
        channel_id=channel_id,
        cost_status=cost_status,
        usage_source=usage_source,
        time_from=time_from,
        time_to=time_to,
    )
    await _maybe_restore(request, conn, time_from=time_from, time_to=time_to)
    return {"total": await call_logs_repo.count_logs(conn, **filters)}


@router.get("/export")
async def export_logs(
    request: Request,
    system_code: str = "",
    module: str = "",
    user_login: str = "",
    api_key_id: str = "",
    alias: str = "",
    status: str = "",
    request_id: str = "",
    trace_id: str = "",
    channel_id: str = "",
    cost_status: str = Query("", pattern="^(PRICED|NO_POLICY|NO_USAGE|PENDING_REVIEW)?$"),
    usage_source: str = Query("", pattern="^(UPSTREAM|ESTIMATED|MISSING)?$"),
    time_from: datetime | None = None,
    time_to: datetime | None = None,
    limit: int = Query(call_logs_repo.EXPORT_MAX_ROWS, ge=1, le=call_logs_repo.EXPORT_MAX_ROWS),
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("log:view")),
):
    """U03：沿用当前查询筛选导出 CSV（权限同列表；导出动作记审计）。"""
    filters = _log_filters(
        system_code=system_code,
        module=module,
        user_login=user_login,
        api_key_id=api_key_id,
        alias=alias,
        status=status,
        request_id=request_id,
        trace_id=trace_id,
        channel_id=channel_id,
        cost_status=cost_status,
        usage_source=usage_source,
        time_from=time_from,
        time_to=time_to,
    )
    await _maybe_restore(request, conn, time_from=time_from, time_to=time_to)
    rows = await call_logs_repo.export_logs(conn, limit=limit, **filters)
    async with conn.transaction():
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": user.staff_id,
                "action": "call_log.export",
                "resource_type": "call_log",
                "resource_id": None,
                "after_data": {"filters": {key: str(value) for key, value in filters.items() if value}},
                "request_id": request.headers.get("x-request-id", ""),
            },
        )
    headers = [col.strip() for col in call_logs_repo.EXPORT_COLS.split(",")]

    def _iter_csv():
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(headers)
        yield buf.getvalue()
        buf.seek(0)
        buf.truncate(0)
        for row in rows:
            writer.writerow([row.get(col) for col in headers])
            yield buf.getvalue()
            buf.seek(0)
            buf.truncate(0)

    filename = "model-call-logs.csv"
    return StreamingResponse(
        _iter_csv(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/archives", response_model=Page[ArchiveManifest])
async def list_archives(
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("log:view")),
):
    """冷数据归档段清单：按时间段倒序，供管理台查看 / 手动恢复。"""
    items = await archive_service.list_archives(conn, offset=(page - 1) * size, limit=size)
    return {"page": page, "size": size, "items": items}


@router.post("/archives/{archive_id}/restore")
async def restore_archive(
    archive_id: int,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("log:view")),
):
    """手动恢复单个归档段到 hypertable（自动恢复失败时的兜底入口）。"""
    storage = get_state(request).oss_storage
    if storage is None:
        raise NotFound("OSS 未启用，无法恢复归档数据")
    cur = await conn.execute(
        f"SELECT {archive_service.MANIFEST_COLS} FROM call_log_archive_manifest WHERE id = %s",  # noqa: S608 - 常量列清单
        (archive_id,),
    )
    manifest = await cur.fetchone()
    if manifest is None:
        raise NotFound(f"归档段 {archive_id} 不存在")
    result = await archive_service.restore_segment(conn, storage, manifest)
    async with conn.transaction():
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": user.staff_id,
                "action": "call_log.archive_restore",
                "resource_type": "call_log",
                "resource_id": str(archive_id),
                "after_data": result,
                "request_id": request.headers.get("x-request-id", ""),
            },
        )
    return result


@router.get("/{request_id}/attachments/{index}/download", response_class=Response)
async def download_attachment(
    request: Request,
    request_id: str,
    index: int,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("log:view")),
):
    """下载调用日志附件：按日志元数据 oss_key 从 OSS 取回并带原文件名输出（附件内容不进日志）。"""
    row = await call_logs_repo.find_by_request_id(conn, request_id)
    if row is None:
        raise NotFound(f"调用日志 {request_id} 不存在")
    metas = row.get("attachments") or []
    if not isinstance(metas, list) or index < 0 or index >= len(metas):
        raise NotFound("附件不存在")
    meta = metas[index] if isinstance(metas[index], dict) else {}
    oss_key = str(meta.get("oss_key") or "")
    if not oss_key:
        raise NotFound("该附件未归档到 OSS")
    storage = get_state(request).oss_storage
    if storage is None:
        raise NotFound("OSS 未启用，无法下载附件")
    try:
        data = await storage.get(key=oss_key)
    except StorageError as exc:
        raise NotFound("附件对象不存在或已过期") from exc
    filename = str(meta.get("name") or f"attachment-{index}").strip() or f"attachment-{index}"
    ascii_name = "".join(ch if ch.isascii() and ch.isprintable() and ch not in '"\\' else "_" for ch in filename)
    media_type = str(meta.get("content_type") or meta.get("type") or "application/octet-stream")
    disposition = f"attachment; filename=\"{ascii_name or 'attachment'}\"; filename*=UTF-8''{quote(filename)}"
    headers = {
        "Content-Disposition": disposition,
        "X-Content-Type-Options": "nosniff",
    }
    return Response(content=data, media_type=media_type, headers=headers)


@router.get("/{request_id}", response_model=CallLog)
async def get_log_by_request_id(
    request_id: str,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("log:view")),
):
    row = await call_logs_repo.find_by_request_id(conn, request_id)
    if row is None:
        raise NotFound(f"调用日志 {request_id} 不存在")
    return row
