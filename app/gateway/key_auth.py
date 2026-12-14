"""调用面 Key 鉴权：哈希查快照，校验状态 / 过期 / 系统绑定。"""

from __future__ import annotations

import hmac
from dataclasses import dataclass

from lunz.core.timeutil import utcnow

from app.crypto import hash_api_key
from app.errors import InvalidApiKey, SystemMismatch
from app.runtime.snapshot import SnapshotStore


@dataclass
class KeyIdentity:
    key_id: str
    key_prefix: str
    owner_type: str
    key_type: str
    bound_system_id: str | None
    rpm_override: int | None
    tpm_override: int | None
    system_code: str | None  # 绑定系统的编码（快照反查）


def authenticate_key(
    store: SnapshotStore,
    plaintext: str,
    *,
    pepper: str,
) -> KeyIdentity:
    """验证明文 Key。任何失败都是 INVALID_API_KEY，不区分原因（防探测）。"""
    if not plaintext or len(plaintext) < 16:
        raise InvalidApiKey()
    digest = hash_api_key(plaintext, pepper)
    row = store.key_by_hash(digest)
    if row is None:
        # 恒定时间比较防时序探测：查不到也做一次比对
        hmac.compare_digest(digest, "0" * 64)
        raise InvalidApiKey()
    if row["status"] != "ACTIVE":
        raise InvalidApiKey()
    expires = row.get("expires_at")
    if expires is not None and expires <= utcnow():
        raise InvalidApiKey()

    system_code: str | None = None
    if row.get("bound_system_id"):
        for code, system in store._systems.items():
            if system["id"] == row["bound_system_id"]:
                system_code = code
                break

    return KeyIdentity(
        key_id=row["id"],
        key_prefix=row["key_prefix"],
        owner_type=row["owner_type"],
        key_type=row["key_type"],
        bound_system_id=row.get("bound_system_id"),
        rpm_override=row.get("rpm_override"),
        tpm_override=row.get("tpm_override"),
        system_code=system_code,
    )


def check_system_binding(identity: KeyIdentity, reported_system: str | None) -> None:
    """Key 绑了系统时，上报系统必须一致（req2/req6 口径）。"""
    if (
        identity.bound_system_id
        and reported_system
        and identity.system_code
        and reported_system != identity.system_code
    ):
        raise SystemMismatch(
            f"Key 绑定系统为 {identity.system_code}，与上报系统 {reported_system} 不一致",
        )
