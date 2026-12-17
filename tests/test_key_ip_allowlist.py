"""API Key 来源 IP 白名单：规范化与命中判定（纯单元）。"""

import pytest
from lunz.core.errors import ValidationFailed

from app.gateway.key_auth import _ip_allowed
from app.services.keys_service import _validate_allowed_ips


@pytest.mark.parametrize("cidr", ["0.0.0.0/0", "::/0", "192.0.2.1/0"])
def test_normalize_rejects_open_cidr(cidr: str) -> None:
    with pytest.raises(ValidationFailed):
        _validate_allowed_ips([cidr])


def test_normalize_accepts_ip_and_cidr() -> None:
    assert _validate_allowed_ips(["127.0.0.1", "10.0.0.0/8"]) == ["127.0.0.1", "10.0.0.0/8"]


def test_empty_allowlist_passes() -> None:
    assert _ip_allowed([], "8.8.8.8")


def test_allowlist_hit_and_miss() -> None:
    allowed_ips = ["10.0.0.0/8", "192.168.1.1"]
    assert _ip_allowed(allowed_ips, "10.1.2.3")
    assert not _ip_allowed(allowed_ips, "11.0.0.1")
