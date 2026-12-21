"""工号格式领域规则：ZR + 8 位数字，大小写不敏感。

口径：企业身份体系工号形如 ZR12345678（UCS 登录名，staff.zr_employee_no 大写存储）。
网关调用面把 X-GW-User 统一转小写后留痕，因此格式判断必须大小写不敏感，
避免 zr12345678 与 ZR12345678 被判为不同结果。登录侧与管理台共用本规则。
"""

from __future__ import annotations

import re

_EMPLOYEE_NO_PATTERN = re.compile(r"^zr\d{8}$", re.IGNORECASE)


def is_valid_employee_no(text: str | None) -> bool:
    """是否为合法工号：ZR + 8 位数字，大小写不敏感；空值返回 False。"""
    return bool(text) and _EMPLOYEE_NO_PATTERN.match(text) is not None
