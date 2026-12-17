"""控制台角色映射与登录门槛（req2）。"""

from __future__ import annotations

import base64
import json

import pytest
from lunz.core.errors import Forbidden, Unauthenticated

from app.api.deps import role_mapping
from app.config import Settings, UcsSettings
from app.services import auth_service


def _jwt(payload: dict) -> str:
    def b64(obj: dict) -> str:
        raw = json.dumps(obj, separators=(",", ":")).encode()
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    return f"{b64({'alg': 'none'})}.{b64(payload)}.x"


def test_role_mapping_from_settings() -> None:
    settings = Settings(
        ucs=UcsSettings(
            role_map={"UCS_AIGW_ADMIN": "admin", "UCS_OTHER": "viewer"},
            required_roles=["admin"],
        )
    )
    mapping = role_mapping(settings)
    assert mapping.map_roles(["UCS_AIGW_ADMIN", "IRRELEVANT"]) == ["admin"]
    assert mapping.has_required_role(["UCS_AIGW_ADMIN"])
    assert not mapping.has_required_role(["UCS_OTHER"])


def test_roles_from_token() -> None:
    token = _jwt({"roles": ["UCS_AIGW_ADMIN", "x"], "name": "张三"})
    assert auth_service._roles_from_token(token) == ["UCS_AIGW_ADMIN", "x"]


@pytest.mark.asyncio
async def test_login_rejects_without_required_role(monkeypatch) -> None:
    settings = Settings(ucs=UcsSettings(role_map={"UCS_AIGW_ADMIN": "admin"}, required_roles=["admin"]))
    monkeypatch.setattr(auth_service, "get_settings", lambda: settings)

    class FakeUcs:
        menus_url = ""

        async def password_login(self, username: str, password: str) -> dict:
            return {"access_token": _jwt({"roles": ["NOPE"], "user_name": username}), "refresh_token": "r"}

    with pytest.raises(Forbidden):
        await auth_service.login(None, FakeUcs(), username="ZR00000001", password="x")  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_login_rejects_disabled_staff(monkeypatch) -> None:
    settings = Settings(ucs=UcsSettings(required_roles=[]))
    monkeypatch.setattr(auth_service, "get_settings", lambda: settings)

    class FakeUcs:
        menus_url = ""

        async def password_login(self, username: str, password: str) -> dict:
            return {"access_token": _jwt({"roles": [], "user_name": username})}

    class FakeConn:
        pass

    async def fake_find(conn, username):
        return {"id": "ST0000000001", "status": "DISABLED", "name": "x", "zr_employee_no": username}

    monkeypatch.setattr(auth_service.staff_repo, "find_staff_by_employee_no", fake_find)

    with pytest.raises(Unauthenticated, match="停用"):
        await auth_service.login(FakeConn(), FakeUcs(), username="ZR00000001", password="x")  # type: ignore[arg-type]
