"""网关错误类型：通用错误直接用 lunz-core；本文件只定义网关特有错误。

历史说明：脚手架期曾在本文件定义通用错误，现已全部由 lunz.core.errors 提供。
"""

from __future__ import annotations

from lunz.core.errors import (
    ApiError,
    BadRequest,
    Conflict,
    Forbidden,
    NotFound,
    Unauthenticated,
    ValidationFailed,
)

__all__ = [
    "ApiError",
    "BadRequest",
    "Conflict",
    "Forbidden",
    "AliasHasNoCandidates",
    "ChannelNotVerified",
    "ChannelTestFailed",
    "InvalidApiKey",
    "Killed",
    "LastActiveRoute",
    "ModelNotPublished",
    "NoAvailableUpstream",
    "RateLimitUnavailable",
    "NotFound",
    "KeyIpForbidden",
    "SdkVersionTooOld",
    "SourceFieldRequired",
    "Unauthenticated",
    "ValidationFailed",
]


class InvalidApiKey(Unauthenticated):
    code = "INVALID_API_KEY"
    default_message = "API Key 无效或已停用"


class SourceFieldRequired(BadRequest):
    code = "SOURCE_FIELD_REQUIRED"
    default_message = "缺少必填来源字段"

    def __init__(self, missing: list[str], message: str | None = None) -> None:
        super().__init__(message or f"缺少必填来源字段：{', '.join(missing)}", details={"missing": missing})
        self.missing = missing


class KeyTypeForbidden(Forbidden):
    code = "KEY_TYPE_FORBIDDEN"
    default_message = "该类型 Key 不允许此调用"


class KeyIpForbidden(Forbidden):
    code = "KEY_IP_FORBIDDEN"
    default_message = "来源 IP 不在该 Key 的白名单内"


class SdkVersionTooOld(ApiError):
    status_code = 426
    code = "SDK_VERSION_TOO_OLD"
    default_message = "SDK 版本过低，请升级"


class ModelNotPublished(NotFound):
    code = "MODEL_NOT_PUBLISHED"
    default_message = "模型别名未发布或不存在"


class NoAvailableUpstream(ApiError):
    status_code = 503
    code = "NO_AVAILABLE_UPSTREAM"
    default_message = "无可用上游（全部熔断或停用）"


class RateLimitUnavailable(ApiError):
    """Redis 不可用时限额无法判定：不静默放行（技术文档 §5.6），显式 503。"""

    status_code = 503
    code = "RATELIMIT_UNAVAILABLE"
    default_message = "限额服务暂不可用，请稍后重试"


class Killed(ApiError):
    status_code = 503
    code = "KILLED"
    default_message = "调用已被关停"

    def __init__(self, reason: str, *, layer: str = "", message: str | None = None) -> None:
        super().__init__(message or f"调用已被关停：{reason}", details={"layer": layer, "reason": reason})
        self.layer = layer


class ChannelNotVerified(Conflict):
    code = "CHANNEL_NOT_VERIFIED"
    default_message = "渠道未通过测连，不能启用"


class ChannelTestFailed(ApiError):
    status_code = 502
    code = "CHANNEL_TEST_FAILED"
    default_message = "渠道测连失败"


class AliasHasNoCandidates(Conflict):
    code = "ALIAS_HAS_NO_CANDIDATES"
    default_message = "别名没有候选线路，不能发布"


class LastActiveRoute(Conflict):
    code = "LAST_ACTIVE_ROUTE"
    default_message = "不能停用最后一条可用线路"
