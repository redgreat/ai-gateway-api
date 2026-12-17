"""来源字段：X-GW-System / X-GW-Module / X-GW-User / X-GW-Trace-Id / X-GW-Sdk-Version。

req9 口径：Key 不绑系统时 system 也必填（网关默认契约）；系统登记的 required_fields 可放宽 module/user。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.errors import SourceFieldRequired

HEADER_SYSTEM = "x-gw-system"
HEADER_MODULE = "x-gw-module"
HEADER_USER = "x-gw-user"
HEADER_TRACE = "x-gw-trace-id"
HEADER_SDK = "x-gw-sdk-version"
HEADER_CONVERSATION = "x-gw-conversation-id"

_SYSTEM_PATTERN = re.compile(r"^[a-z][a-z0-9_]{1,31}$")
_MODULE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_USER_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]{0,63}$")
_TRACE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")


@dataclass
class SourceFields:
    system_code: str
    module: str | None
    user_login: str | None
    trace_id: str | None
    sdk_version: str | None
    conversation_id: str | None
    missing: list[str]


def _clean(headers: dict[str, str], name: str) -> str | None:
    value = headers.get(name, "").strip()
    return value or None


def extract_source_fields(
    headers: dict[str, str],
    *,
    required_fields: dict | None = None,
    system_must_exist: bool = True,
) -> SourceFields:
    """提取并校验来源字段。

    - system 永远必填且必须符合编码格式；
    - module/user 是否必填看系统契约 required_fields（默认都必填）；
    - 缺必填不抛错而由上层决定？——不，按契约直接抛 SOURCE_FIELD_REQUIRED，
      missing 列表进 details，同时进日志。
    """
    required = {"module": True, "user": True}
    if required_fields:
        required.update({k: bool(v) for k, v in required_fields.items() if k in ("module", "user")})

    system_code = _clean(headers, HEADER_SYSTEM)
    module = _clean(headers, HEADER_MODULE)
    user = _clean(headers, HEADER_USER)
    trace_id = _clean(headers, HEADER_TRACE)
    sdk_version = _clean(headers, HEADER_SDK)
    conversation_id = _clean(headers, HEADER_CONVERSATION)

    missing: list[str] = []
    if system_must_exist and not system_code:
        missing.append("system")
    if required.get("module") and not module:
        missing.append("module")
    if required.get("user") and not user:
        missing.append("user")

    invalid: list[str] = []
    if system_code and not _SYSTEM_PATTERN.match(system_code):
        invalid.append("system")
    if module and not _MODULE_PATTERN.match(module):
        invalid.append("module")
    if user and not _USER_PATTERN.match(user):
        invalid.append("user")
    if trace_id and not _TRACE_PATTERN.match(trace_id):
        trace_id = None  # trace_id 格式不符静默丢弃，不拒绝调用
    if invalid:
        missing = missing + [f"{item}(格式非法)" for item in invalid]

    if missing:
        raise SourceFieldRequired(missing)

    return SourceFields(
        system_code=system_code or "",
        module=module,
        user_login=user,
        trace_id=trace_id,
        sdk_version=sdk_version,
        conversation_id=conversation_id,
        missing=missing,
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


def enforce_required_fields(source: SourceFields, required_fields: dict | None) -> None:
    """第二阶段校验：拿到系统契约后，按契约要求补验 module/user 必填。

    调用面顺序：extract 时系统未知（只能放松校验），鉴权后查快照拿到系统契约再调本函数。
    required_fields 缺省视为两者皆必填（与登记默认值一致）。
    """
    required = {"module": True, "user": True}
    if required_fields:
        required.update({k: bool(v) for k, v in required_fields.items() if k in ("module", "user")})
    missing: list[str] = []
    if required.get("module") and not source.module:
        missing.append("module")
    if required.get("user") and not source.user_login:
        missing.append("user")
    if missing:
        raise SourceFieldRequired(missing)
