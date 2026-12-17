"""调用面 Key 鉴权：哈希查快照，校验 IP 白名单 / 状态 / 过期 / 绑定员工状态。"""

from __future__ import annotations

import hmac
import ipaddress
from dataclasses import dataclass

from lunz.core.timeutil import utcnow

from app.crypto import hash_api_key
from app.errors import InvalidApiKey, KeyIpForbidden
from app.runtime.snapshot import SnapshotStore


@dataclass
class KeyIdentity:
    key_id: str
    key_prefix: str
    owner_type: str
    key_type: str
    bound_staff_id: str | None
    rpm_override: int | None
    tpm_override: int | None


def _ip_allowed(allowed_ips: object, client_ip: str | None) -> bool:
    """来源 IP 白名单校验（鉴权首道）。空/NULL 不限制；支持单 IP 与 CIDR。

    配置了白名单但取不到客户端 IP 时按拒绝处理（白名单语义是「只允许这些来源」）。
    """
    if not allowed_ips or not isinstance(allowed_ips, list) or not allowed_ips:
        return True
    if not client_ip:
        return False
    try:
        ip = ipaddress.ip_address(client_ip)
    except ValueError:
        return False
    for entry in allowed_ips:
        try:
            text = str(entry).strip()
            if not text:
                continue
            if "/" in text:
                if ip in ipaddress.ip_network(text, strict=False):
                    return True
            elif ip == ipaddress.ip_address(text):
                return True
        except ValueError:
            continue
    return False


def authenticate_key(
    store: SnapshotStore,
    plaintext: str,
    *,
    pepper: str,
    client_ip: str | None = None,
) -> KeyIdentity:
    """验证明文 Key。状态/过期失败都是 INVALID_API_KEY（防探测）；IP 白名单单独报错（管理员自查需要）。"""
    if not plaintext or len(plaintext) < 16:
        raise InvalidApiKey()
    digest = hash_api_key(plaintext, pepper)
    row = store.key_by_hash(digest)
    if row is None:
        # 恒定时间比较防时序探测：查不到也做一次比对
        hmac.compare_digest(digest, "0" * 64)
        raise InvalidApiKey()

    # 鉴权首道：来源 IP 白名单（在状态判定之前——不配 IP 的Key 不受影响）
    if not _ip_allowed(row.get("allowed_ips"), client_ip):
        raise KeyIpForbidden()

    if row["status"] != "ACTIVE":
        raise InvalidApiKey()
    expires = row.get("expires_at")
    if expires is not None and expires <= utcnow():
        raise InvalidApiKey()

    # 个人 Key 双保险：绑定员工已停用/离职时 Key 同步失效（staff 停用联动之外的快照兜底，30s 内收敛）
    if row["owner_type"] == "PERSONAL" and row.get("bound_staff_id"):
        staff = store.staff(row["bound_staff_id"])
        if staff is None or staff.get("status") != "ACTIVE":
            raise InvalidApiKey()

    return KeyIdentity(
        key_id=row["id"],
        key_prefix=row["key_prefix"],
        owner_type=row["owner_type"],
        key_type=row["key_type"],
        bound_staff_id=row.get("bound_staff_id"),
        rpm_override=row.get("rpm_override"),
        tpm_override=row.get("tpm_override"),
    )
