"""API Key 来源 IP 白名单：规范化与命中判定（纯单元）。"""

from __future__ import annotations

import pytest
from lunz.core.errors import ValidationFailed

from app.errors import IpNotAllowed
from app.gateway.key_auth import KeyIdentity, check_allowed_ip, normalize_allowed_ips


def _identity(ips: list[str]) -> KeyIdentity:
    return KeyIdentity(
        key_id="AK0000000001",
        key_prefix="sk-gw-xxxxxx",
        owner_type="SYSTEM",
        key_type="MODEL",
        bound_system_id=None,
        bound_staff_id=None,
        bound_employee_no=None,
        rpm_override=None,
        tpm_override=None,
        system_code=None,
        allowed_ips=ips,
    )


def test_normalize_rejects_open_cidr() -> None:
    with pytest.raises(ValidationFailed):
        normalize_allowed_ips(["0.0.0.0/0"])


def test_normalize_accepts_ip_and_cidr() -> None:
    assert normalize_allowed_ips(["127.0.0.1", "10.0.0.0/8"]) == ["127.0.0.1", "10.0.0.0/8"]


def test_empty_allowlist_passes() -> None:
    check_allowed_ip(_identity([]), "8.8.8.8")


def test_allowlist_hit_and_miss() -> None:
    identity = _identity(["10.0.0.0/8", "192.168.1.1"])
    check_allowed_ip(identity, "10.1.2.3")
    with pytest.raises(IpNotAllowed):
        check_allowed_ip(identity, "11.0.0.1")
