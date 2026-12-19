"""来源字段：X-GW-System / X-GW-Module / X-GW-User / X-GW-User-Name / X-GW-Trace-Id / X-GW-Sdk-Version。

口径（0016 改版）：
- system 与 sdk_version 永远必传（仅对应用 Key；个人 Key 全免），不进字典；
- module / user / user_name / trace_id 是否必传按系统契约 required_fields（字典 source_field 多选）；
- user（登录账号）与 user_name（姓名）只验非空与长度（≤100，对齐 UCS VARCHAR(100)），不验格式；
- user 登录账号统一小写规范化：企业身份体系登录名大小写不敏感（工号/邮箱），不规范化则
  大小写变体会裂变成多人、绕过 USER 层限额；提取处归一，日志/捕获/限额全链路一致；
  超长拒绝且错误必须写明真实原因（字段、实际长度、上限）；
- module 保留格式校验（req9：字母数字开头，可含 . _ -，最长 64）；
- trace_id 格式不符静默丢弃（不因此拒绝调用）。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from urllib.parse import unquote

from app.domain.employee_no import is_valid_employee_no
from app.errors import SourceFieldRequired

HEADER_SYSTEM = "x-gw-system"
HEADER_MODULE = "x-gw-module"
HEADER_USER = "x-gw-user"
HEADER_USER_NAME = "x-gw-user-name"
HEADER_TRACE = "x-gw-trace-id"
HEADER_SDK = "x-gw-sdk-version"
HEADER_CONVERSATION = "x-gw-conversation-id"
HEADER_ATTACHMENTS = "x-gw-attachments"
HEADER_EXT_PREFIX = "x-gw-ext-"

# X-GW-Attachments / X-GW-Ext-* 规格（req9）
_ATTACHMENTS_MAX_ITEMS = 20
_ATTACHMENTS_MAX_BYTES = 4096
_EXT_MAX_ITEMS = 16
_EXT_KEY_MAX_LEN = 64
_EXT_VALUE_MAX_LEN = 512

# 字典 source_field 的可选必传项（system/sdk_version 永远必传，不在其列）
CONTRACT_FIELDS = ("module", "user", "user_name", "trace_id")

_USER_MAX_LEN = 100  # 对齐 UCS VARCHAR(100)
_SYSTEM_PATTERN = re.compile(r"^[a-z][a-z0-9_]{1,31}$")
_MODULE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_TRACE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")

_FIELD_LABELS = {
    "system": "系统编码",
    "module": "模块",
    "user": "使用人登录账号",
    "user_name": "使用人姓名",
    "trace_id": "链路追踪 ID",
    "sdk_version": "SDK 版本",
}


@dataclass
class SourceFields:
    system_code: str
    module: str | None
    user_login: str | None
    user_name: str | None
    trace_id: str | None
    sdk_version: str | None
    conversation_id: str | None
    missing: list[str]


def _clean(headers: dict[str, str], name: str) -> str | None:
    value = headers.get(name, "").strip()
    return value or None


def extract_source_fields(headers: dict[str, str]) -> SourceFields:
    """提取来源字段并做格式/长度校验（不含必填校验——必填在 Key 类型与系统契约明确后进行）。

    校验失败直接抛 SourceFieldRequired，details 写明真实原因。
    """
    system_code = _clean(headers, HEADER_SYSTEM)
    module = _clean(headers, HEADER_MODULE)
    user = _clean(headers, HEADER_USER)
    if user:
        user = user.lower()  # 登录名大小写不敏感：归一小写，防裂变/防绕过限额
    raw_user_name = _clean(headers, HEADER_USER_NAME)
    # X-GW-User-Name 为 UTF-8 百分号编码（HTTP 头仅 ASCII，SDK 侧编码）；解码失败按原样留痕
    user_name = unquote(raw_user_name) if raw_user_name else None
    trace_id = _clean(headers, HEADER_TRACE)
    sdk_version = _clean(headers, HEADER_SDK)
    conversation_id = _clean(headers, HEADER_CONVERSATION)

    problems: list[str] = []
    if system_code and not _SYSTEM_PATTERN.match(system_code):
        problems.append("system(格式非法：小写字母开头，字母/数字/下划线，2-32 位)")
    if module and not _MODULE_PATTERN.match(module):
        problems.append("module(格式非法：字母数字开头，可含 . _ -，最长 64)")
    if user and len(user) > _USER_MAX_LEN:
        problems.append(f"user(长度 {len(user)} 超过上限 {_USER_MAX_LEN})")
    if user_name and len(user_name) > _USER_MAX_LEN:
        problems.append(f"user_name(长度 {len(user_name)} 超过上限 {_USER_MAX_LEN})")
    if trace_id and not _TRACE_PATTERN.match(trace_id):
        trace_id = None  # trace_id 格式不符静默丢弃，不拒绝调用
    if problems:
        raise SourceFieldRequired(problems)

    return SourceFields(
        system_code=system_code or "",
        module=module,
        user_login=user,
        user_name=user_name,
        trace_id=trace_id,
        sdk_version=sdk_version,
        conversation_id=conversation_id,
        missing=[],
    )


def extract_ext_fields(headers: dict[str, str]) -> dict[str, str] | None:
    """X-GW-Ext-* 扩展字段：≤16 项，键（* 部分）≤64 字符、值 ≤512 字符，全量留痕日志 ext_fields 列。

    超限处理同 trace_id 口径：静默丢弃超限项，不拒绝调用（扩展字段是留痕性质，不进契约必填）。
    """
    out: dict[str, str] = {}
    for name, value in headers.items():
        if not name.startswith(HEADER_EXT_PREFIX):
            continue
        key = name[len(HEADER_EXT_PREFIX) :].strip()
        if not key or len(key) > _EXT_KEY_MAX_LEN:
            continue
        text = (value or "").strip()
        if len(text) > _EXT_VALUE_MAX_LEN:
            continue
        if len(out) >= _EXT_MAX_ITEMS:
            break
        out[key] = text
    return out or None


def extract_header_attachments(headers: dict[str, str]) -> list[dict] | None:
    """X-GW-Attachments：JSON 元数据数组（≤4KB、≤20 项），项含 name/type/size/ref 等。

    与 data_uri 来源附件合并入日志 attachments 列（source=header 区分）。
    解析失败/超限静默丢弃——附件头是留痕性质，不因此拒绝调用。
    """
    raw = headers.get(HEADER_ATTACHMENTS)
    if not raw:
        return None
    text = raw.strip()
    if len(text.encode()) > _ATTACHMENTS_MAX_BYTES:
        return None
    try:
        items = json.loads(text)
    except ValueError:
        return None
    if not isinstance(items, list) or len(items) > _ATTACHMENTS_MAX_ITEMS:
        return None
    out: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            return None
        row = {
            "name": str(item.get("name") or "")[:200],
            "content_type": str(item.get("type") or "")[:100],
            "size_bytes": int(item.get("size") or 0),
            "ref": str(item.get("ref") or "")[:500],
            "source": "header",
        }
        out.append(row)
    return out or None


def enforce_application_contract(source: SourceFields, required_fields: dict | None) -> None:
    """应用 Key 的必传校验：system/sdk_version 永远必传；契约字段按 required_fields 多选。

    required_fields 形如 {"module": true, "user": true, "user_name": false, "trace_id": false}，
    缺省视为 module/user 必填（与登记默认值一致）。
    """
    required = {"module": True, "user": True}
    if required_fields:
        required.update({k: bool(v) for k, v in required_fields.items() if k in CONTRACT_FIELDS})

    missing: list[str] = []
    if not source.system_code:
        missing.append("system")
    if not source.sdk_version:
        missing.append("sdk_version")
    values = {
        "module": source.module,
        "user": source.user_login,
        "user_name": source.user_name,
        "trace_id": source.trace_id,
    }
    for field in CONTRACT_FIELDS:
        if required.get(field) and not values[field]:
            missing.append(field)
    if missing:
        labels = [f"{item}（{_FIELD_LABELS.get(item, item)}）" for item in missing]
        raise SourceFieldRequired(labels)


def enforce_employee_no_format(source: SourceFields, *, required: bool) -> None:
    """工号格式校验（开关开启时）：user 必须是 ZR + 8 位数字（大小写不敏感）。

    - 只校验已上报/必填的 user（空值由 enforce_application_contract 处理，此处不重复报缺失）；
    - 调用面 user 已被提取层统一转小写，故用大小写不敏感规则，zr/ZR 均合法；
    - 校验失败抛 SourceFieldRequired（错误码 SOURCE_FIELD_REQUIRED，落 REJECTED_SOURCE 日志）。
    """
    if not required or not source.user_login:
        return
    if not is_valid_employee_no(source.user_login):
        raise SourceFieldRequired(
            ["user（使用人登录工号，格式应为 ZR + 8 位数字）"],
            message="使用人登录工号格式不符合要求：应为 ZR + 8 位数字",
        )


def version_tuple(text: str) -> tuple[int, ...]:
    """'0.2.1rc1' -> (0, 2, 1)：非数字段按 0 计，用于 SDK 最低版本比较。"""
    parts: list[int] = []
    for seg in re.split(r"[.\-+]", text.strip()):
        match = re.match(r"\d+", seg)
        parts.append(int(match.group()) if match else 0)
    return tuple(parts)


def sdk_version_below(reported: str | None, minimum: str) -> bool:
    """上报版本是否低于最低要求。未上报视为最低（系统声明了契约就必须上报达标版本）。"""
    if not reported:
        return True
    got = version_tuple(reported)
    want = version_tuple(minimum)
    length = max(len(got), len(want))
    got += (0,) * (length - len(got))
    want += (0,) * (length - len(want))
    return got < want
