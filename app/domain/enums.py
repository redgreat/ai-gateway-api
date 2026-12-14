"""领域枚举：与数据库 CHECK 约束一一对应，大写下划线字符串。"""

from __future__ import annotations

from enum import StrEnum


class Protocol(StrEnum):
    OPENAI_COMPATIBLE = "OPENAI_COMPATIBLE"
    AZURE_OPENAI = "AZURE_OPENAI"
    ANTHROPIC = "ANTHROPIC"
    GEMINI = "GEMINI"
    BEDROCK = "BEDROCK"


class ChannelAdminStatus(StrEnum):
    PENDING_VERIFY = "PENDING_VERIFY"
    ACTIVE = "ACTIVE"
    DISABLED = "DISABLED"


class Modality(StrEnum):
    CHAT = "CHAT"
    EMBEDDING = "EMBEDDING"
    AUDIO = "AUDIO"


class AliasStatus(StrEnum):
    DRAFT = "DRAFT"
    PUBLISHED = "PUBLISHED"
    DISABLED = "DISABLED"


class RuleLayer(StrEnum):
    GLOBAL_DEFAULT = "GLOBAL_DEFAULT"
    MODEL = "MODEL"
    API = "API"
    SYSTEM = "SYSTEM"
    MODULE = "MODULE"
    USER = "USER"


class KillLayer(StrEnum):
    MODEL = "MODEL"
    SYSTEM = "SYSTEM"
    MODULE = "MODULE"
    USER = "USER"
    API_KEY = "API_KEY"


class RuleMetric(StrEnum):
    RPM = "RPM"
    TPM = "TPM"
    REQUESTS = "REQUESTS"
    TOKENS = "TOKENS"
    COST = "COST"


class WindowUnit(StrEnum):
    MINUTE = "MINUTE"
    HOUR = "HOUR"
    DAY = "DAY"
    MONTH = "MONTH"


class RuleAction(StrEnum):
    REJECT = "REJECT"
    CIRCUIT_BREAK = "CIRCUIT_BREAK"
    ALERT = "ALERT"


class KillStatus(StrEnum):
    ACTIVE = "ACTIVE"
    LIFTED = "LIFTED"


class AccessMode(StrEnum):
    SDK_PYTHON = "SDK_PYTHON"
    SDK_JAVA = "SDK_JAVA"
    HTTP = "HTTP"


class SystemStatus(StrEnum):
    ACTIVE = "ACTIVE"
    DISABLED = "DISABLED"


class KeyType(StrEnum):
    MODEL = "MODEL"
    INTERNAL_SERVICE = "INTERNAL_SERVICE"


class OwnerType(StrEnum):
    SYSTEM = "SYSTEM"
    PERSONAL = "PERSONAL"
    CUSTOMER = "CUSTOMER"


class KeyStatus(StrEnum):
    ACTIVE = "ACTIVE"
    DISABLED = "DISABLED"


class CallStatus(StrEnum):
    SUCCESS = "SUCCESS"
    UPSTREAM_ERROR = "UPSTREAM_ERROR"
    REJECTED_AUTH = "REJECTED_AUTH"
    REJECTED_SOURCE = "REJECTED_SOURCE"
    REJECTED_LIMIT = "REJECTED_LIMIT"
    REJECTED_KILL = "REJECTED_KILL"
    CLIENT_ABORTED = "CLIENT_ABORTED"
    GATEWAY_ERROR = "GATEWAY_ERROR"


class UsageSource(StrEnum):
    UPSTREAM = "UPSTREAM"
    ESTIMATED = "ESTIMATED"
    MISSING = "MISSING"


class Endpoint(StrEnum):
    CHAT_COMPLETIONS = "chat.completions"
    EMBEDDINGS = "embeddings"


ENDPOINT_MODALITY: dict[Endpoint, Modality] = {
    Endpoint.CHAT_COMPLETIONS: Modality.CHAT,
    Endpoint.EMBEDDINGS: Modality.EMBEDDING,
}
