"""错误码登记表校验：格式 / 唯一性 / 状态码合法 / 调用面码与 SDK 契约同步。

登记表 Docstring 承诺「校验见 tests/test_error_codes.py」——本文件即该校验。
"""

from __future__ import annotations

import re

import app.error_codes as registry

CODE_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")


def _entries() -> dict[str, tuple[str, int, str]]:
    out = {}
    for name in dir(registry):
        if name.startswith("_"):
            continue
        value = getattr(registry, name)
        if isinstance(value, tuple) and len(value) == 3:
            out[name] = value
    return out


class TestRegistryShape:
    def test_all_entries_wellformed(self) -> None:
        entries = _entries()
        assert entries, "登记表不能为空"
        for name, (code, status, message) in entries.items():
            assert CODE_RE.match(code), f"{name}: 错误码须 UPPER_SNAKE_CASE，实际 {code}"
            assert name == code, f"常量名应与码值一致：{name} != {code}"
            assert 400 <= status <= 599, f"{code}: HTTP 状态须 4xx/5xx，实际 {status}"
            assert message and message.strip(), f"{code}: 中文含义必填"

    def test_codes_unique(self) -> None:
        entries = _entries()
        codes = [code for code, _, _ in entries.values()]
        assert len(codes) == len(set(codes)), "错误码重复"
        statuses = {}
        for code, status, _ in entries.values():
            if code in statuses:
                assert statuses[code] == status, f"{code} 状态码不一致"
            statuses[code] = status


class TestSdkContractSync:
    """调用面错误码必须在 SDK _CODE_MAP 有映射（SDK 是调用方契约）。"""

    INVOKE_FACE_CODES = {
        "INVALID_API_KEY",
        "SOURCE_FIELD_REQUIRED",
        "KEY_TYPE_FORBIDDEN",
        "KEY_IP_FORBIDDEN",
        "SDK_VERSION_TOO_OLD",
        "MODEL_NOT_PUBLISHED",
        "NO_AVAILABLE_UPSTREAM",
        "KILLED",
        "RATE_LIMITED",
        "MODEL_CIRCUIT_OPEN",
        "MODALITY_MISMATCH",
    }

    def test_invoke_codes_in_registry(self) -> None:
        entries = _entries()
        missing = self.INVOKE_FACE_CODES - set(entries)
        assert not missing, f"调用面码未登记：{missing}"

    def test_sdk_covers_invoke_codes(self) -> None:
        sdk_errors = "D:/github/ai-gateway/ai-gateway-sdk/python/src/ai_gateway/errors.py"
        try:
            with open(sdk_errors, encoding="utf-8") as fh:
                sdk_src = fh.read()
        except FileNotFoundError:
            return  # SDK 仓不在旁时跳过（CI 单仓场景）
        missing = [code for code in self.INVOKE_FACE_CODES if f'"{code}"' not in sdk_src]
        assert not missing, f"SDK 未映射调用面错误码：{missing}——改错误码须同步 SDK（仓规约）"
