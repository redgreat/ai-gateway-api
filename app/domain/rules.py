"""路由规则领域逻辑：target_key 规范化、限额规则编译、关停匹配。"""

from __future__ import annotations

from typing import Any

from lunz.core.errors import ValidationFailed

from app.domain.enums import KillLayer, RuleLayer

# target JSONB -> target_key 的规范化：键序固定、空值剔除

_LAYER_KEY_ORDER: dict[str, tuple[str, ...]] = {
    "GLOBAL_DEFAULT": (),
    "MODEL": ("alias",),
    "API": ("key_prefix",),
    "SYSTEM": ("system_code",),
    "MODULE": ("system_code", "module"),
    "USER": ("user",),
    "API_KEY": ("key_prefix",),
}

_TARGET_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$"


def normalize_target_key(layer: str, target: dict[str, Any]) -> str:
    """由结构化 target 生成查找键：`MODULE:crm:visit_summary`。

    缺字段 / 多字段 / 类型错误抛 ValidationFailed。
    """
    if layer not in {item.value for item in RuleLayer} and layer not in {item.value for item in KillLayer}:
        raise ValidationFailed(fields={"layer": f"未知层级 {layer}"})
    if not isinstance(target, dict):
        raise ValidationFailed(fields={"target": "必须是对象"})

    required = _LAYER_KEY_ORDER.get(layer, ())
    cleaned = {key: str(value).strip() for key, value in target.items() if value not in (None, "")}
    unknown = set(cleaned) - set(required)
    if unknown:
        raise ValidationFailed(fields={"target": f"层级 {layer} 不接受字段：{', '.join(sorted(unknown))}"})
    missing = [key for key in required if key not in cleaned]
    if missing:
        raise ValidationFailed(fields={"target": f"层级 {layer} 缺少字段：{', '.join(missing)}"})

    if layer == "GLOBAL_DEFAULT":
        return "GLOBAL_DEFAULT"
    parts = [layer, *(cleaned[key] for key in required)]
    if layer == "USER":
        # 登录名大小写不敏感（与提取层同口径）：规则键统一小写，管理员照 UCS 大写工号录入也能命中
        parts[1] = parts[1].lower()
    return ":".join(parts)


def kill_lookup_keys(
    *,
    alias: str | None,
    system_code: str | None,
    module: str | None,
    user: str | None,
    key_prefix: str | None,
) -> dict[str, str]:
    """一次调用的关停查找键集合：{layer: target_key}。只生成字段齐全的层级。"""
    out: dict[str, str] = {}
    if alias:
        out["MODEL"] = f"MODEL:{alias}"
    if key_prefix:
        out["API_KEY"] = f"API_KEY:{key_prefix}"
    if system_code:
        out["SYSTEM"] = f"SYSTEM:{system_code}"
        if module:
            out["MODULE"] = f"MODULE:{system_code}:{module}"
    if user:
        # USER 层全局登录名维度（0016）：个人 Key 与对接系统上报的同一登录名合并命中
        out["USER"] = f"USER:{user.lower()}"
    return out


def rate_limit_lookup_keys(
    *,
    alias: str | None,
    system_code: str | None,
    module: str | None,
    user: str | None,
    key_prefix: str | None,
) -> list[tuple[str, str]]:
    """限额规则查找键，按优先级从高到低：USER > MODULE > SYSTEM > API > MODEL > GLOBAL_DEFAULT。"""
    out: list[tuple[str, str]] = []
    if user:
        out.append(("USER", f"USER:{user.lower()}"))
    if system_code and module:
        out.append(("MODULE", f"MODULE:{system_code}:{module}"))
    if system_code:
        out.append(("SYSTEM", f"SYSTEM:{system_code}"))
    if key_prefix:
        out.append(("API", f"API:{key_prefix}"))
    if alias:
        out.append(("MODEL", f"MODEL:{alias}"))
    out.append(("GLOBAL_DEFAULT", "GLOBAL_DEFAULT"))
    return out


def exceeds_limit(usage: float, threshold: float, estimate: float = 0) -> bool:
    """预估恰好用满可放行；不带预估的试算和后置指标在已用满时命中。"""
    if estimate > 0:
        return usage + estimate > threshold
    return usage >= threshold
