"""领域单元测试：crypto / target_key 规范化 / 状态机 / 来源字段 / 选路。"""

from __future__ import annotations

import base64

import pytest
from lunz.core.errors import Conflict, ValidationFailed

from app.crypto import (
    decode_master_key,
    decrypt_secret,
    encrypt_secret,
    generate_api_key,
    hash_api_key,
    key_prefix_of,
    secret_fingerprint,
)
from app.domain.employee_no import is_valid_employee_no
from app.domain.rules import kill_lookup_keys, normalize_target_key, rate_limit_lookup_keys
from app.domain.statemachines import channel_deletable, check_alias_transition, check_channel_transition
from app.errors import SourceFieldRequired
from app.gateway.selector import compile_candidates, weighted_pick
from app.gateway.source_fields import enforce_application_contract, enforce_employee_no_format, extract_source_fields
from app.runtime.snapshot import SnapshotStore

MASTER_KEY = base64.b64encode(b"k" * 32).decode()


class TestCrypto:
    def test_encrypt_roundtrip(self) -> None:
        key = decode_master_key(MASTER_KEY)
        blob = encrypt_secret("sk-live-secret-abc", key)
        assert decrypt_secret(blob, key) == "sk-live-secret-abc"

    def test_wrong_key_fails(self) -> None:
        key = decode_master_key(MASTER_KEY)
        blob = encrypt_secret("secret", key)
        other = base64.b64encode(b"x" * 32).decode()
        with pytest.raises(Exception):  # noqa: B017 - 解密失败类型由 cryptography 内部决定
            decrypt_secret(blob, decode_master_key(other))

    def test_fingerprint_no_plaintext(self) -> None:
        fp = secret_fingerprint("sk-abcdef123456")
        assert "abcdef" not in fp
        assert fp.startswith("…")

    def test_api_key_generation(self) -> None:
        plaintext = generate_api_key("sk-gw")
        assert plaintext.startswith("sk-gw-")
        assert len(plaintext) > 30
        assert key_prefix_of(plaintext) == plaintext[:12]
        h1 = hash_api_key(plaintext, "pepper")
        assert h1 == hash_api_key(plaintext, "pepper")
        assert h1 != hash_api_key(plaintext, "other")


class TestTargetKey:
    def test_module_key(self) -> None:
        assert normalize_target_key("MODULE", {"system_code": "crm", "module": "visit"}) == "MODULE:crm:visit"

    def test_global_default(self) -> None:
        assert normalize_target_key("GLOBAL_DEFAULT", {}) == "GLOBAL_DEFAULT"

    def test_missing_field(self) -> None:
        with pytest.raises(ValidationFailed):
            normalize_target_key("MODULE", {"system_code": "crm"})

    def test_unknown_field_rejected(self) -> None:
        with pytest.raises(ValidationFailed):
            normalize_target_key("SYSTEM", {"system_code": "crm", "module": "x"})

    def test_user_key(self) -> None:
        assert normalize_target_key("USER", {"user": "zr00000001"}) == "USER:zr00000001"

    def test_user_target_key_case_normalized(self) -> None:
        # 管理员照 UCS 大写工号录入也能命中（调用侧登录名已归一小写）
        assert normalize_target_key("USER", {"user": "ZR00000001"}) == "USER:zr00000001"


class TestLookupKeys:
    def test_kill_keys(self) -> None:
        keys = kill_lookup_keys(alias="gpt", system_code="crm", module="m1", user="u1", key_prefix="sk-gw-abcde")
        assert keys["MODEL"] == "MODEL:gpt"
        assert keys["MODULE"] == "MODULE:crm:m1"
        assert keys["USER"] == "USER:u1"
        assert keys["API_KEY"] == "API_KEY:sk-gw-abcde"

    def test_rate_limit_priority_order(self) -> None:
        keys = rate_limit_lookup_keys(alias="gpt", system_code="crm", module="m1", user="u1", key_prefix="pfx")
        layers = [layer for layer, _ in keys]
        assert layers == ["USER", "MODULE", "SYSTEM", "API", "MODEL", "GLOBAL_DEFAULT"]


class TestStateMachines:
    def test_channel_pending_to_active(self) -> None:
        check_channel_transition("PENDING_VERIFY", "ACTIVE")  # 不抛

    def test_channel_illegal(self) -> None:
        with pytest.raises(Conflict):
            check_channel_transition("PENDING_VERIFY", "DISABLED")

    def test_channel_deletable(self) -> None:
        assert channel_deletable("PENDING_VERIFY", False) is True
        assert channel_deletable("ACTIVE", True) is False
        assert channel_deletable("PENDING_VERIFY", True) is False

    def test_alias_transitions(self) -> None:
        check_alias_transition("DRAFT", "PUBLISHED")
        check_alias_transition("PUBLISHED", "DISABLED")
        with pytest.raises(Conflict):
            check_alias_transition("DISABLED", "DRAFT")


class TestSourceFields:
    def test_full_headers(self) -> None:
        source = extract_source_fields(
            {
                "x-gw-system": "crm",
                "x-gw-module": "visit",
                "x-gw-user": "zr00000001",
                "x-gw-user-name": "张三",
                "x-gw-trace-id": "t-1",
                "x-gw-sdk-version": "0.1.0",
            }
        )
        assert source.system_code == "crm"
        assert source.module == "visit"
        assert source.user_login == "zr00000001"
        assert source.user_name == "张三"

    def test_missing_never_rejected_at_extract(self) -> None:
        # extract 只做格式/长度校验；必填校验在 enforce_application_contract（契约明确后）
        source = extract_source_fields({"x-gw-system": "crm"})
        assert source.system_code == "crm"
        assert source.module is None

    def test_user_over_length_rejected_with_reason(self) -> None:
        with pytest.raises(SourceFieldRequired) as exc_info:
            extract_source_fields({"x-gw-system": "crm", "x-gw-user": "a" * 101})
        # 错误必须写明真实原因：字段、实际长度、上限
        assert "101" in str(exc_info.value.missing) or "101" in str(exc_info.value)

    def test_user_login_case_normalized(self) -> None:
        # 登录名大小写不敏感：统一小写，防裂变多人/绕过 USER 层限额
        source = extract_source_fields({"x-gw-system": "crm", "x-gw-user": "ZR00000001"})
        assert source.user_login == "zr00000001"

    def test_user_format_not_validated(self) -> None:
        # user/user_name 只验空与长度，不验格式（0016 改版）
        source = extract_source_fields({"x-gw-system": "crm", "x-gw-user": "任意格式@张三#"})
        assert source.user_login == "任意格式@张三#"

    def test_invalid_system_format_rejected(self) -> None:
        with pytest.raises(SourceFieldRequired):
            extract_source_fields({"x-gw-system": "CRM_UPPER"})

    def test_contract_enforcement_defaults(self) -> None:
        source = extract_source_fields({"x-gw-system": "crm", "x-gw-sdk-version": "0.1.0"})
        with pytest.raises(SourceFieldRequired):
            enforce_application_contract(source, None)  # 缺省 module/user 必填

    def test_contract_enforcement_multiselect(self) -> None:
        source = extract_source_fields({"x-gw-system": "crm", "x-gw-sdk-version": "0.1.0", "x-gw-module": "m1"})
        # 契约只勾 module：通过
        enforce_application_contract(source, {"module": True, "user": False, "user_name": False, "trace_id": False})
        # 契约勾 user_name：缺失拒绝
        with pytest.raises(SourceFieldRequired):
            enforce_application_contract(source, {"module": True, "user": False, "user_name": True})


class TestEmployeeNoFormat:
    def test_is_valid_employee_no(self) -> None:
        # 大小写不敏感：ZR / zr / Zr 均合法
        assert is_valid_employee_no("ZR12345678")
        assert is_valid_employee_no("zr00000001")
        assert is_valid_employee_no("Zr00000001")
        # 非法：位数不足/超出、非数字、前缀错误、空
        assert not is_valid_employee_no("ZR1234567")
        assert not is_valid_employee_no("ZR123456789")
        assert not is_valid_employee_no("ZR1234567a")
        assert not is_valid_employee_no("XR12345678")
        assert not is_valid_employee_no("")
        assert not is_valid_employee_no(None)

    def test_enforce_employee_no_format_disabled(self) -> None:
        source = extract_source_fields({"x-gw-system": "crm", "x-gw-user": "not-a-employee"})
        enforce_employee_no_format(source, required=False)  # 关闭时任意格式通过

    def test_enforce_employee_no_format_enabled(self) -> None:
        # 开启时：提取层已转小写，zr+8位通过
        source = extract_source_fields({"x-gw-system": "crm", "x-gw-user": "ZR12345678"})
        enforce_employee_no_format(source, required=True)
        # 非法格式拒绝
        bad = extract_source_fields({"x-gw-system": "crm", "x-gw-user": "zhangsan@example.com"})
        with pytest.raises(SourceFieldRequired) as exc_info:
            enforce_employee_no_format(bad, required=True)
        assert "ZR" in str(exc_info.value)

    def test_enforce_employee_no_format_skips_empty(self) -> None:
        # 缺失由必填校验负责，格式校验不重复报缺失
        source = extract_source_fields({"x-gw-system": "crm"})
        enforce_employee_no_format(source, required=True)

    def test_snapshot_preparse_switch(self) -> None:
        store = SnapshotStore(master_key=decode_master_key(MASTER_KEY))
        store.apply_rows(
            {"sys_settings": [
                {"setting_key": "gateway.user_employee_no_format_required", "setting_value": True},
            ]}
        )
        assert store.user_employee_no_required is True
        assert store.setting("gateway.user_employee_no_format_required") is True
        # 重载关闭后属性同步更新（模拟热生效）
        store.apply_rows(
            {"sys_settings": [
                {"setting_key": "gateway.user_employee_no_format_required", "setting_value": False},
            ]}
        )
        assert store.user_employee_no_required is False
        # 字符串真值兼容
        store.apply_rows(
            {"sys_settings": [
                {"setting_key": "gateway.user_employee_no_format_required", "setting_value": "true"},
            ]}
        )
        assert store.user_employee_no_required is True


class TestSelector:
    def test_weighted_pick_priority_order(self) -> None:
        candidates = compile_candidates(
            [
                {"channel_model_id": "cm1", "channel_id": "c1", "upstream_model": "m", "priority": 1, "weight": 100},
                {"channel_model_id": "cm2", "channel_id": "c2", "upstream_model": "m", "priority": 0, "weight": 100},
            ]
        )
        ordered = weighted_pick(candidates)
        assert ordered[0].channel_model_id == "cm2"  # priority 小者优先

    def test_weighted_distribution(self) -> None:
        candidates = compile_candidates(
            [
                {"channel_model_id": "heavy", "channel_id": "c1", "upstream_model": "m", "priority": 0, "weight": 900},
                {"channel_model_id": "light", "channel_id": "c2", "upstream_model": "m", "priority": 0, "weight": 100},
            ]
        )
        import random

        rng = random.Random(42)  # noqa: S311 - 测试固定种子
        counts = {"heavy": 0, "light": 0}
        for _ in range(200):
            ordered = weighted_pick(candidates, rng=rng)
            counts[ordered[0].channel_model_id] += 1
        assert counts["heavy"] > counts["light"] * 3  # 大致 9:1


class TestExtractWidgetCodes:
    """UCS 菜单 widget 提取：镜像 CRM WidgetAuthorisationTest 参考用例。"""

    def test_authorised_widget_is_accepted(self) -> None:
        from lunz.ucs import authorised_widget_ids as _extract_widget_codes

        menu = [
            {
                "widgets": [
                    {"id": "channel:edit", "authorised": True},
                    {"id": "channel:delete", "authorised": False},
                ],
                "children": [{"widgets": [{"id": "model:view", "authorised": True}]}],
            }
        ]
        codes = _extract_widget_codes(menu)
        assert codes == {"channel:edit", "model:view"}

    def test_data_wrapper_and_case_variants(self) -> None:
        from lunz.ucs import authorised_widget_ids as _extract_widget_codes

        menu = {"data": [{"Widgets": [{"Id": "price:view", "Authorised": True}]}]}
        assert _extract_widget_codes(menu) == {"price:view"}

    def test_unauthorised_and_missing_id_excluded(self) -> None:
        from lunz.ucs import authorised_widget_ids as _extract_widget_codes

        menu = [
            {
                "widgets": [
                    {"id": "channel:edit", "authorised": False},
                    {"id": "", "authorised": True},
                    {"authorised": True},
                    {"id": "log:view"},  # 无 authorised 字段视同未授权
                ]
            }
        ]
        assert _extract_widget_codes(menu) == set()

    def test_empty_and_non_object_input(self) -> None:
        from lunz.ucs import authorised_widget_ids as _extract_widget_codes

        assert _extract_widget_codes(None) == set()
        assert _extract_widget_codes([]) == set()
        assert _extract_widget_codes({"data": None}) == set()
        assert _extract_widget_codes("not-a-menu") == set()
