"""调用面 Key 鉴权：哈希查快照，校验状态 / 过期 / 系统绑定 / 个人 Key 员工状态 / IP 白名单。"""

from __future__ import annotations

import hmac
import ipaddress
from dataclasses import dataclass, field

from lunz.core.errors import ValidationFailed
from lunz.core.timeutil import utcnow

from app.crypto import hash_api_key
from app.domain.enums import OwnerType
from app.errors import InvalidApiKey, IpNotAllowed, SystemMismatch
from app.runtime.snapshot import SnapshotStore

# 产品原型：不接受全网段放行
_FORBIDDEN_NETWORKS = ("0.0.0.0/0", "::/0")


@dataclass
class KeyIdentity:
    key_id: str
    key_prefix: str
    owner_type: str
    key_type: str
    bound_system_id: str | None
    bound_staff_id: str | None
    bound_employee_no: str | None
    rpm_override: int | None
    tpm_override: int | None
    system_code: str | None  # 绑定系统的编码（快照反查）
    allowed_ips: list[str] = field(default_factory=list)

    @property
    def is_personal(self) -> bool:
        return self.owner_type == OwnerType.PERSONAL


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

    # 个人 Key：绑定员工停用/缺失时立即失效（U07 / accept「账号停用」）
    if row.get("owner_type") == OwnerType.PERSONAL:
        if not row.get("bound_staff_id") or row.get("bound_staff_status") != "ACTIVE":
            raise InvalidApiKey()

    system_code: str | None = None
    if row.get("bound_system_id"):
        for code, system in store._systems.items():
            if system["id"] == row["bound_system_id"]:
                system_code = code
                break

    raw_ips = row.get("allowed_ips") or []
    allowed_ips = [str(item) for item in raw_ips] if isinstance(raw_ips, list) else []

    return KeyIdentity(
        key_id=row["id"],
        key_prefix=row["key_prefix"],
        owner_type=row["owner_type"],
        key_type=row["key_type"],
        bound_system_id=row.get("bound_system_id"),
        bound_staff_id=row.get("bound_staff_id"),
        bound_employee_no=row.get("bound_employee_no"),
        rpm_override=row.get("rpm_override"),
        tpm_override=row.get("tpm_override"),
        system_code=system_code,
        allowed_ips=allowed_ips,
    )


def check_system_binding(identity: KeyIdentity, reported_system: str | None) -> None:
    """Key 绑了系统时，上报系统必须一致（req2/req6 口径）。个人 Key 不校验系统绑定。"""
    if identity.is_personal:
        return
    if (
        identity.bound_system_id
        and reported_system
        and identity.system_code
        and reported_system != identity.system_code
    ):
        raise SystemMismatch(
            f"Key 绑定系统为 {identity.system_code}，与上报系统 {reported_system} 不一致",
        )


def normalize_allowed_ips(raw: list[str] | None) -> list[str]:
    """签发/更新时规范化白名单：去空、拒全网段、校验 CIDR/单地址。"""
    if not raw:
        return []
    out: list[str] = []
    for item in raw:
        text = str(item).strip()
        if not text:
            continue
        if text in _FORBIDDEN_NETWORKS:
            raise ValidationFailed(fields={"allowed_ips": f"不接受 {text}"})
        try:
            if "/" in text:
                ipaddress.ip_network(text, strict=False)
            else:
                ipaddress.ip_address(text)
        except ValueError as exc:
            raise ValidationFailed(fields={"allowed_ips": f"非法地址或网段：{text}"}) from exc
        out.append(text)
    return out


def check_allowed_ip(identity: KeyIdentity, client_ip: str | None) -> None:
    """空白名单不限制；有名单时 client_ip 必须命中（单地址或 CIDR）。"""
    if not identity.allowed_ips:
        return
    if not client_ip:
        raise IpNotAllowed("无法识别来源 IP")
    try:
        addr = ipaddress.ip_address(client_ip)
    except ValueError as exc:
        raise IpNotAllowed(f"来源 IP 非法：{client_ip}") from exc
    for entry in identity.allowed_ips:
        try:
            if "/" in entry:
                if addr in ipaddress.ip_network(entry, strict=False):
                    return
            elif addr == ipaddress.ip_address(entry):
                return
        except ValueError:
            continue
    raise IpNotAllowed(f"来源 IP {client_ip} 不在 Key 白名单内")


def apply_personal_key_attribution(identity: KeyIdentity, source) -> dict:
    """个人 Key（U07）：归属一律记绑定员工；自报 system/module/user 仅留痕不采信。

    返回写入调用日志 ext 的标记；并改写 source.user_login。
    """
    ext: dict = {}
    reported_user = source.user_login
    if identity.bound_employee_no:
        source.user_login = identity.bound_employee_no
    if source.system_code:
        ext["personal_key_reported_system"] = True
    if reported_user and reported_user != source.user_login:
        ext["reported_user"] = reported_user
    if source.module:
        ext["reported_module"] = source.module
    return ext
