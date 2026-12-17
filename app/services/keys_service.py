"""API Key 服务：签发（明文仅此一次）/ 更新 / 启停 / 删除。"""

from __future__ import annotations

import ipaddress
from typing import Any

from lunz.core.errors import Conflict, NotFound, ValidationFailed
from psycopg import AsyncConnection

from app.crypto import generate_api_key, hash_api_key, key_prefix_of
from app.repositories import admin_logs_repo, keys_repo, models_repo, settings_repo
from app.repositories.admin_logs_repo import sanitize_snapshot

_COPY_CONFIG_KEY_PLACEHOLDER = "<粘贴你签发时保存的 Key>"  # noqa: S105 - 占位符非密码


def _validate_allowed_ips(value: Any) -> list[str]:
    """IP 白名单校验：每项须为合法 IP 或 CIDR；空列表视为不限制。"""
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValidationFailed(fields={"allowed_ips": "必须是数组"})
    out: list[str] = []
    for entry in value:
        text = str(entry).strip()
        if not text:
            continue
        try:
            if "/" in text:
                network = ipaddress.ip_network(text, strict=False)
                if network.prefixlen == 0:
                    raise ValidationFailed(fields={"allowed_ips": f"不接受全网段：{text}"})
            else:
                ipaddress.ip_address(text)
        except ValueError as exc:
            raise ValidationFailed(fields={"allowed_ips": f"非法 IP/CIDR：{text}"}) from exc
        out.append(text)
    return out


async def _setting_value(conn: AsyncConnection, key: str, default: Any = None) -> Any:
    row = await settings_repo.find_by_key(conn, key)
    if row is None:
        return default
    return row.get("setting_value", default)


async def create_key(
    conn: AsyncConnection,
    *,
    values: dict[str, Any],
    pepper: str,
    key_prefix: str,
    operator_id: str,
    request_id: str = "",
) -> dict[str, Any]:
    """签发 Key：返回行 + plaintext（仅此一次）。"""
    plaintext = generate_api_key(key_prefix)
    values["key_prefix"] = key_prefix_of(plaintext)
    values["key_hash"] = hash_api_key(plaintext, pepper)
    values["created_by_id"] = operator_id
    values["allowed_ips"] = _validate_allowed_ips(values.get("allowed_ips"))
    # 个人 Key 默认带更严限额（sys_settings 可配默认值；表单显式传入时以表单为准）
    if values.get("owner_type") == "PERSONAL":
        if values.get("rpm_override") is None:
            values["rpm_override"] = await _setting_value(conn, "invoke.personal_key_default_rpm", 30)
        if values.get("tpm_override") is None:
            values["tpm_override"] = await _setting_value(conn, "invoke.personal_key_default_tpm", 100000)
    async with conn.transaction():
        row = await keys_repo.insert_key(conn, values)
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "api_key.create",
                "resource_type": "api_key",
                "resource_id": row["id"],
                "after_data": sanitize_snapshot(row),
                "request_id": request_id,
            },
        )
    copy_config = await render_copy_config(conn, row["id"], key_plaintext=plaintext, key_row=row)
    return {**row, "plaintext": plaintext, "copy_config": copy_config}


async def list_keys(
    conn: AsyncConnection,
    *,
    page: int,
    size: int,
    keyword: str = "",
    key_type: str = "",
    status: str = "",
) -> list[dict[str, Any]]:
    return await keys_repo.list_keys(
        conn,
        offset=(page - 1) * size,
        limit=size,
        keyword=keyword,
        key_type=key_type,
        status=status,
    )


async def count_keys(conn: AsyncConnection, *, keyword: str = "", key_type: str = "", status: str = "") -> int:
    return await keys_repo.count_keys(conn, keyword=keyword, key_type=key_type, status=status)


async def get_key(conn: AsyncConnection, key_id: str) -> dict[str, Any]:
    row = await keys_repo.find_key(conn, key_id)
    if row is None:
        raise NotFound(f"API Key {key_id} 不存在")
    return row


async def update_key(
    conn: AsyncConnection, key_id: str, *, version: int, changes: dict[str, Any], operator_id: str, request_id: str = ""
) -> dict[str, Any]:
    before = await get_key(conn, key_id)
    if "allowed_ips" in changes:
        changes["allowed_ips"] = _validate_allowed_ips(changes["allowed_ips"])
    async with conn.transaction():
        row = await keys_repo.update_key(conn, key_id, version, changes, operator_id)
        if row is None:
            raise Conflict("版本冲突，请刷新后重试")
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "api_key.update",
                "resource_type": "api_key",
                "resource_id": key_id,
                "before_data": sanitize_snapshot(before),
                "after_data": sanitize_snapshot(row),
                "request_id": request_id,
            },
        )
    return row


async def set_status(
    conn: AsyncConnection, key_id: str, *, status: str, version: int, operator_id: str, request_id: str = ""
) -> dict[str, Any]:
    before = await get_key(conn, key_id)
    async with conn.transaction():
        row = await keys_repo.set_key_status(conn, key_id, status, version, operator_id)
        if row is None:
            raise Conflict("版本冲突，请刷新后重试")
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "api_key.enable" if status == "ACTIVE" else "api_key.disable",
                "resource_type": "api_key",
                "resource_id": key_id,
                "before_data": sanitize_snapshot(before),
                "after_data": sanitize_snapshot(row),
                "request_id": request_id,
            },
        )
    return row


async def delete_key(conn: AsyncConnection, key_id: str, *, operator_id: str, request_id: str = "") -> None:
    before = await get_key(conn, key_id)
    if before["status"] != "DISABLED":
        raise Conflict("Key 须先停用才可删除")
    async with conn.transaction():
        done = await keys_repo.soft_delete_key(conn, key_id, operator_id)
        if not done:
            raise Conflict("Key 不可删除")
        await admin_logs_repo.insert_operation_log(
            conn,
            {
                "staff_id": operator_id,
                "action": "api_key.delete",
                "resource_type": "api_key",
                "resource_id": key_id,
                "before_data": sanitize_snapshot(before),
                "request_id": request_id,
            },
        )


def _render_template(template: str, *, base_url: str, key: str, models: list[str] | None = None) -> str:
    """模板渲染：{base_url} {key} {models} 占位符。未知占位符原样保留（模板可自由扩展文案）。"""
    out = template.replace("{base_url}", base_url).replace("{key}", key)
    if models is not None:
        models_text = "\n".join(f"- {name}" for name in models) or "- （暂无已发布模型）"
        out = out.replace("{models}", models_text)
    return out


async def render_copy_config(
    conn: AsyncConnection,
    key_id: str,
    *,
    key_plaintext: str | None = None,
    key_row: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """复制配置片段渲染：按 Key 类型/所属选择模板与 base_url。

    key_plaintext 仅签发瞬间传入（真实 Key 嵌入确认框）；列表复制为占位符 + 提示。
    返回 {content, hint, has_real_key}。
    """
    row = key_row or await get_key(conn, key_id)
    key_type = row["key_type"]
    owner_type = row["owner_type"]
    key_text = key_plaintext or _COPY_CONFIG_KEY_PLACEHOLDER

    if key_type == "INTERNAL_SERVICE":
        base_url = await _setting_value(conn, "integration.base_url.mcp", "")
        template = await _setting_value(conn, "integration.snippet.mcp", "{base_url}\n{key}")
        content = _render_template(str(template), base_url=str(base_url), key=key_text)
        hint = (
            "内部服务 Key · MCP 接入配置。将 JSON 合并进客户端 mcpServers 配置；"
            "AI 提示词：「你已配置 ai-gateway MCP 服务，可调用其提供的工具」。"
        )
    elif owner_type == "CUSTOMER":
        base_url = await _setting_value(conn, "integration.base_url.customer", "")
        template = await _setting_value(conn, "integration.snippet.customer", "base_url: {base_url}\napi_key: {key}")
        content = _render_template(str(template), base_url=str(base_url), key=key_text)
        hint = "客户 Key · 对外接入配置。"
    else:
        base_url = await _setting_value(conn, "integration.base_url.openai", "")
        template = await _setting_value(
            conn, "integration.snippet.model", "base_url: {base_url}\napi_key: {key}\n{models}"
        )
        aliases = await models_repo.list_published_alias_names(conn)
        content = _render_template(str(template), base_url=str(base_url), key=key_text, models=aliases)
        if owner_type == "PERSONAL":
            hint = "个人 Key · 模型接入配置。无需携带任何来源字段头；用量统一计入绑定员工的人员限额。"
        else:
            hint = (
                "应用 Key · 模型接入配置。调用须携带 X-GW-System / X-GW-Sdk-Version，"
                "并按系统契约携带 X-GW-Module / X-GW-User 等来源字段。"
            )
    if key_plaintext is None:
        hint += " Key 位置为占位符，复制后请替换为签发时保存的明文。"
    return {"content": content, "hint": hint, "has_real_key": key_plaintext is not None}
