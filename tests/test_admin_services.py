"""管理面服务层集成测试：真实 PG，覆盖渠道/模型/系统/Key/路由/账号全链路。"""

from __future__ import annotations

import base64

import httpx
import pytest
import respx  # noqa: F401 - 保持导入一致性
from lunz.core.errors import Conflict, NotFound

from app.config import Settings, UcsSettings
from app.crypto import decode_master_key, hash_api_key
from app.services import channels_service, keys_service, models_service, routing_service, staff_service, systems_service

pytestmark = pytest.mark.realpg

MASTER_KEY = decode_master_key(base64.b64encode(b"k" * 32).decode())
OPERATOR = "ST0000000001"


@pytest.fixture()
async def conn(db_pool, migrated_dsn):
    async with db_pool.connection() as connection:
        yield connection


@pytest.fixture()
async def operator_id(conn):
    """建档操作员。"""
    cur = await conn.execute("INSERT INTO staff (zr_employee_no, name) VALUES ('ZR00000001', 'op') RETURNING id")
    row = await cur.fetchone()
    await conn.commit()
    return row["id"]


async def make_channel(conn, operator, name="ch-1") -> dict:
    return await channels_service.create_channel(
        conn,
        values={
            "name": name,
            "protocol": "OPENAI_COMPATIBLE",
            "base_url": "https://upstream.test.local",
            "secret": "sk-upstream-secret",
            "billing_mode": "PAYG",
        },
        master_key=MASTER_KEY,
        operator_id=operator,
    )


async def make_published_alias(conn, operator, alias="gpt-test") -> dict:
    channel = await make_channel(conn, operator, name=f"ch-{alias}")
    # 测连通过后激活（直接置 last_test_ok 模拟）
    await conn.execute("UPDATE channels SET last_test_ok = TRUE, last_test_at = now() WHERE id = %s", (channel["id"],))
    await channels_service.activate_channel(conn, str(channel["id"]), operator_id=operator)
    model = await channels_service.add_channel_model(
        conn,
        str(channel["id"]),
        values={"upstream_model": "gpt-real-1", "modality": "CHAT", "capabilities": {"stream": True}},
        operator_id=operator,
    )
    from conftest import make_published_price_policy

    policy = await make_published_price_policy(conn, operator, name=f"计价-{alias}")
    alias_row = await models_service.create_alias(
        conn,
        values={"alias": alias, "modality": "CHAT", "display_name": "测试", "price_policy_id": policy["id"]},
        operator_id=operator,
    )
    await models_service.add_route(
        conn,
        str(alias_row["id"]),
        values={"channel_model_id": model["id"], "priority": 0, "weight": 100},
        operator_id=operator,
    )
    published = await models_service.publish_alias(conn, str(alias_row["id"]), operator_id=operator)
    return {"channel": channel, "model": model, "alias": published}


class TestChannels:
    async def test_create_encrypts_secret(self, conn, operator_id) -> None:
        row = await make_channel(conn, operator_id)
        assert row["admin_status"] == "PENDING_VERIFY"
        assert row["secret_fingerprint"].startswith("…")
        assert "secret_ciphertext" not in row  # 默认查询不返回密文
        # 审计同事务写入
        cur = await conn.execute("SELECT count(*) AS n FROM admin_operation_logs WHERE resource_id = %s", (row["id"],))
        assert (await cur.fetchone())["n"] == 1

    async def test_activate_requires_test(self, conn, operator_id) -> None:
        row = await make_channel(conn, operator_id)
        with pytest.raises(Conflict):
            await channels_service.activate_channel(conn, str(row["id"]), operator_id=operator_id)

    async def test_full_lifecycle(self, conn, operator_id) -> None:
        row = await make_channel(conn, operator_id)
        await conn.execute("UPDATE channels SET last_test_ok = TRUE WHERE id = %s", (row["id"],))
        activated = await channels_service.activate_channel(conn, str(row["id"]), operator_id=operator_id)
        assert activated["admin_status"] == "ACTIVE"
        assert activated["ever_activated"] is True
        # 启用过不可删除
        with pytest.raises(Conflict):
            await channels_service.delete_channel(conn, str(row["id"]), operator_id=operator_id)
        disabled = await channels_service.disable_channel(conn, str(row["id"]), operator_id=operator_id)
        assert disabled["admin_status"] == "DISABLED"

    async def test_disable_blocked_when_last_candidate_of_published_alias(self, conn, operator_id) -> None:
        """停用会让已发布别名失去最后一个可用候选 → 拒绝，错误信息列出受影响别名。"""
        bundle = await make_published_alias(conn, operator_id, alias="gpt-last")
        other = await make_published_alias(conn, operator_id, alias="gpt-last-b")
        channel_id = str(bundle["channel"]["id"])
        with pytest.raises(Conflict) as exc_info:
            await channels_service.disable_channel(conn, channel_id, operator_id=operator_id)
        message = str(exc_info.value)
        assert "gpt-last" in message
        assert "gpt-last-b" not in message  # 另一别名走的是另一渠道，不受影响
        # 拒绝后渠道仍为启用
        assert (await channels_service.get_channel(conn, channel_id))["admin_status"] == "ACTIVE"
        # 别名先停用后，渠道可以停用（成功路径保持）
        await models_service.disable_alias(conn, str(bundle["alias"]["id"]), operator_id=operator_id)
        disabled = await channels_service.disable_channel(conn, channel_id, operator_id=operator_id)
        assert disabled["admin_status"] == "DISABLED"
        assert other["alias"]["status"] == "PUBLISHED"

    async def test_disable_allowed_when_alias_has_other_available_candidate(self, conn, operator_id) -> None:
        """别名在其他启用渠道还有可用候选（修订已发布）时，停用本渠道放行。"""
        bundle = await make_published_alias(conn, operator_id, alias="gpt-multi")
        backup = await make_channel(conn, operator_id, name="ch-backup")
        await conn.execute("UPDATE channels SET last_test_ok = TRUE WHERE id = %s", (backup["id"],))
        await channels_service.activate_channel(conn, str(backup["id"]), operator_id=operator_id)
        backup_model = await channels_service.add_channel_model(
            conn,
            str(backup["id"]),
            values={"upstream_model": "gpt-real-2", "modality": "CHAT"},
            operator_id=operator_id,
        )
        alias_id = str(bundle["alias"]["id"])
        await models_service.add_route(
            conn, alias_id, values={"channel_model_id": backup_model["id"]}, operator_id=operator_id
        )
        # 候选链未重新发布前，运行时仍只走主渠道 → 仍应拒绝
        with pytest.raises(Conflict, match="gpt-multi"):
            await channels_service.disable_channel(conn, str(bundle["channel"]["id"]), operator_id=operator_id)
        await models_service.publish_alias(conn, alias_id, operator_id=operator_id)
        disabled = await channels_service.disable_channel(conn, str(bundle["channel"]["id"]), operator_id=operator_id)
        assert disabled["admin_status"] == "DISABLED"
        assert disabled["active_alias_references"] >= 1

    async def test_pending_channel_deletable(self, conn, operator_id) -> None:
        row = await make_channel(conn, operator_id)
        await channels_service.delete_channel(conn, str(row["id"]), operator_id=operator_id)
        with pytest.raises(NotFound):
            await channels_service.get_channel(conn, str(row["id"]))

    async def test_secret_rotation_on_update(self, conn, operator_id) -> None:
        row = await make_channel(conn, operator_id)
        updated = await channels_service.update_channel(
            conn,
            str(row["id"]),
            version=int(row["version"]),
            changes={"secret": "sk-new-secret-2"},
            master_key=MASTER_KEY,
            operator_id=operator_id,
        )
        assert updated["secret_fingerprint"] != row["secret_fingerprint"]

    async def test_version_conflict(self, conn, operator_id) -> None:
        row = await make_channel(conn, operator_id)
        await channels_service.update_channel(
            conn,
            str(row["id"]),
            version=int(row["version"]),
            changes={"name": "new-name"},
            master_key=MASTER_KEY,
            operator_id=operator_id,
        )
        with pytest.raises(Conflict):
            await channels_service.update_channel(
                conn,
                str(row["id"]),
                version=int(row["version"]),
                changes={"name": "other"},
                master_key=MASTER_KEY,
                operator_id=operator_id,
            )


class TestModels:
    async def test_publish_creates_revision(self, conn, operator_id) -> None:
        bundle = await make_published_alias(conn, operator_id)
        alias = bundle["alias"]
        assert alias["status"] == "PUBLISHED"
        assert alias["revision"]["revision_no"] == 1
        candidates = alias["revision"]["candidates"]
        assert len(candidates) == 1
        assert candidates[0]["upstream_model"] == "gpt-real-1"

    async def test_publish_without_candidates_fails(self, conn, operator_id) -> None:
        from conftest import make_published_price_policy

        policy = await make_published_price_policy(conn, operator_id, name="计价-empty")
        alias = await models_service.create_alias(
            conn,
            values={"alias": "empty-alias", "modality": "CHAT", "price_policy_id": policy["id"]},
            operator_id=operator_id,
        )
        with pytest.raises(Conflict):
            await models_service.publish_alias(conn, str(alias["id"]), operator_id=operator_id)

    async def test_publish_requires_price_policy(self, conn, operator_id) -> None:
        """发布门槛：未绑价格策略拒绝（原型验收：计价策略必填且已发布）。"""
        from lunz.core.errors import BadRequest

        alias = await models_service.create_alias(
            conn, values={"alias": "no-policy-alias", "modality": "CHAT"}, operator_id=operator_id
        )
        with pytest.raises(BadRequest, match="计价策略"):
            await models_service.publish_alias(conn, str(alias["id"]), operator_id=operator_id)

    async def test_rollback_uses_history_candidates(self, conn, operator_id) -> None:
        bundle = await make_published_alias(conn, operator_id, alias="gpt-rb")
        alias = bundle["alias"]
        first_revision_id = alias["revision"]["id"]
        rolled = await models_service.publish_alias(
            conn, str(alias["id"]), operator_id=operator_id, source_revision_id=str(first_revision_id)
        )
        assert rolled["revision"]["revision_no"] == 2
        assert rolled["revision"]["source_revision_id"] == first_revision_id

    async def test_route_priority_saved_returned_and_published(self, conn, operator_id) -> None:
        """前端提交候选 priority/weight：新增与修改均能保存并返回，发布后进入修订候选链。"""
        bundle = await make_published_alias(conn, operator_id, alias="gpt-prio")
        backup = await make_channel(conn, operator_id, name="ch-prio-backup")
        await conn.execute("UPDATE channels SET last_test_ok = TRUE WHERE id = %s", (backup["id"],))
        await channels_service.activate_channel(conn, str(backup["id"]), operator_id=operator_id)
        backup_model = await channels_service.add_channel_model(
            conn,
            str(backup["id"]),
            values={"upstream_model": "gpt-real-2", "modality": "CHAT"},
            operator_id=operator_id,
        )
        alias_id = str(bundle["alias"]["id"])
        added = await models_service.add_route(
            conn,
            alias_id,
            values={"channel_model_id": backup_model["id"], "priority": 7, "weight": 30},
            operator_id=operator_id,
        )
        assert (added["priority"], added["weight"]) == (7, 30)
        updated = await models_service.update_route(
            conn, str(added["id"]), version=added["version"], changes={"priority": 3}, operator_id=operator_id
        )
        assert (updated["priority"], updated["weight"]) == (3, 30)
        listed = {r["id"]: r for r in await models_service.list_routes(conn, alias_id)}
        assert (listed[added["id"]]["priority"], listed[added["id"]]["weight"]) == (3, 30)
        published = await models_service.publish_alias(conn, alias_id, operator_id=operator_id)
        by_model = {c["channel_model_id"]: c for c in published["revision"]["candidates"]}
        assert (by_model[backup_model["id"]]["priority"], by_model[backup_model["id"]]["weight"]) == (3, 30)
        assert by_model[bundle["model"]["id"]]["priority"] == 0

    async def test_modality_mismatch_rejected(self, conn, operator_id) -> None:
        bundle = await make_published_alias(conn, operator_id, alias="gpt-mm")
        channel = bundle["channel"]
        embed_model = await channels_service.add_channel_model(
            conn,
            str(channel["id"]),
            values={"upstream_model": "embed-1", "modality": "EMBEDDING"},
            operator_id=operator_id,
        )
        from lunz.core.errors import BadRequest

        with pytest.raises(BadRequest):
            await models_service.add_route(
                conn,
                str(bundle["alias"]["id"]),
                values={"channel_model_id": embed_model["id"]},
                operator_id=operator_id,
            )


class TestSystemsAndKeys:
    async def test_system_crud_and_key_binding(self, conn, operator_id) -> None:
        system = await systems_service.create_system(
            conn,
            values={"system_code": "crm", "name": "CRM", "access_mode": "SDK_PYTHON"},
            operator_id=operator_id,
        )
        assert system["status"] == "ACTIVE"
        key = await keys_service.create_key(
            conn,
            values={
                "name": "crm-prod",
                "key_type": "MODEL",
                "owner_type": "SYSTEM",
            },
            pepper="pepper",
            key_prefix="sk-gw",
            operator_id=operator_id,
        )
        assert key["plaintext"].startswith("sk-gw-")
        assert key["key_prefix"] == key["plaintext"][:12]
        # 明文不出现在存储行
        stored = await keys_service.get_key(conn, str(key["id"]))
        assert "plaintext" not in stored
        # 哈希可检索
        from app.repositories import keys_repo

        found = await keys_repo.find_key_by_hash(conn, hash_api_key(key["plaintext"], "pepper"))
        assert found is not None and found["id"] == key["id"]

    async def test_delete_system_with_keys_allowed(self, conn, operator_id) -> None:
        """Key 不再绑定系统（0017）：系统删除不受 Key 存在约束。"""
        system = await systems_service.create_system(
            conn, values={"system_code": "erp", "name": "ERP", "access_mode": "HTTP"}, operator_id=operator_id
        )
        await keys_service.create_key(
            conn,
            values={"name": "erp-key", "key_type": "MODEL", "owner_type": "SYSTEM"},
            pepper="pepper",
            key_prefix="sk-gw",
            operator_id=operator_id,
        )
        await systems_service.set_status(
            conn, str(system["id"]), status="DISABLED", version=int(system["version"]), operator_id=operator_id
        )
        await systems_service.delete_system(conn, str(system["id"]), operator_id=operator_id)

    async def test_duplicate_system_code_rejected(self, conn, operator_id) -> None:
        await systems_service.create_system(
            conn, values={"system_code": "dup", "name": "A", "access_mode": "HTTP"}, operator_id=operator_id
        )
        with pytest.raises(Conflict):
            await systems_service.create_system(
                conn, values={"system_code": "dup", "name": "B", "access_mode": "HTTP"}, operator_id=operator_id
            )


class TestRouting:
    async def test_rule_target_key_normalized(self, conn, operator_id) -> None:
        await systems_service.create_system(
            conn, values={"system_code": "crm", "name": "CRM", "access_mode": "SDK_PYTHON"}, operator_id=operator_id
        )
        rule = await routing_service.create_rule(
            conn,
            values={
                "layer": "MODULE",
                "target": {"system_code": "crm", "module": "visit"},
                "metric": "RPM",
                "window_unit": "MINUTE",
                "threshold": 100,
                "action": "REJECT",
            },
            operator_id=operator_id,
        )
        assert rule["target_key"] == "MODULE:crm:visit"

    async def test_kill_create_and_lift(self, conn, operator_id) -> None:
        kill = await routing_service.create_kill(
            conn,
            values={"layer": "MODEL", "target": {"alias": "gpt-4o"}, "reason": "上游故障排查"},
            operator_id=operator_id,
        )
        assert kill["status"] == "ACTIVE"
        assert kill["target_key"] == "MODEL:gpt-4o"
        # 重复关停同目标拒绝
        with pytest.raises(Conflict):
            await routing_service.create_kill(
                conn,
                values={"layer": "MODEL", "target": {"alias": "gpt-4o"}, "reason": "再次"},
                operator_id=operator_id,
            )
        lifted = await routing_service.lift_kill(conn, str(kill["id"]), operator_id=operator_id)
        assert lifted["status"] == "LIFTED"
        # 解除后可再关停
        again = await routing_service.create_kill(
            conn,
            values={"layer": "MODEL", "target": {"alias": "gpt-4o"}, "reason": "再次"},
            operator_id=operator_id,
        )
        assert again["status"] == "ACTIVE"


class TestStaff:
    async def test_self_disable_rejected(self, conn, operator_id) -> None:
        staff = await staff_service.get_staff(conn, operator_id)
        with pytest.raises(Conflict):
            await staff_service.set_status(
                conn, operator_id, status="DISABLED", version=int(staff["version"]), operator_id=operator_id
            )

    async def test_disable_other(self, conn, operator_id) -> None:
        cur = await conn.execute("INSERT INTO staff (zr_employee_no, name) VALUES ('ZR00000002', 'other') RETURNING id")
        other = (await cur.fetchone())["id"]
        staff = await staff_service.get_staff(conn, other)
        updated = await staff_service.set_status(
            conn, other, status="DISABLED", version=int(staff["version"]), operator_id=operator_id
        )
        assert updated["status"] == "DISABLED"

    @staticmethod
    def _ucs_settings():
        return Settings(
            ucs=UcsSettings(
                token_url="https://ucs.test.local/oauth/token",
                menus_url="https://ucs.test.local/api/menus",
                client_id="test-client",
                client_secret="test-secret",
            )
        )

    @respx.mock
    async def test_list_syncs_department_with_binding(self, conn, operator_id) -> None:
        respx.post("https://ucs.test.local/oauth/token").respond(200, json={"access_token": "x", "expires_in": 3600})
        detail = respx.get("https://ucs.test.local/api/v1/user/users/u-1").respond(
            200, json={"data": {"departmentName": " 数据部 "}}
        )
        await conn.execute(
            """INSERT INTO identity_bindings (staff_id, provider, external_id, external_login)
               VALUES (%s, 'UCS', 'u-1', 'ZR00000001')""",
            (operator_id,),
        )
        await conn.commit()
        async with httpx.AsyncClient() as client:
            rows = await staff_service.list_staff(
                conn, page=1, size=10, http_client=client, settings=self._ucs_settings()
            )
        assert detail.called
        assert rows[0]["department"] == "数据部"
        cur = await conn.execute("SELECT department FROM staff WHERE id = %s", (operator_id,))
        assert (await cur.fetchone())["department"] == "数据部"
        await conn.commit()

    @respx.mock
    async def test_list_marks_empty_department_without_binding(self, conn, operator_id) -> None:
        respx.post("https://ucs.test.local/oauth/token").respond(200, json={"access_token": "x", "expires_in": 3600})
        async with httpx.AsyncClient() as client:
            rows = await staff_service.list_staff(
                conn, page=1, size=10, http_client=client, settings=self._ucs_settings()
            )
        assert rows[0]["department"] == ""
        cur = await conn.execute("SELECT department FROM staff WHERE id = %s", (operator_id,))
        assert (await cur.fetchone())["department"] == ""
        await conn.commit()

    @respx.mock
    async def test_list_keeps_null_when_ucs_detail_fails(self, conn, operator_id) -> None:
        respx.post("https://ucs.test.local/oauth/token").respond(200, json={"access_token": "x", "expires_in": 3600})
        respx.get("https://ucs.test.local/api/v1/user/users/u-1").respond(500, json={})
        await conn.execute(
            """INSERT INTO identity_bindings (staff_id, provider, external_id, external_login)
               VALUES (%s, 'UCS', 'u-1', 'ZR00000001')""",
            (operator_id,),
        )
        await conn.commit()
        async with httpx.AsyncClient() as client:
            rows = await staff_service.list_staff(
                conn, page=1, size=10, http_client=client, settings=self._ucs_settings()
            )
        assert rows[0]["department"] is None
        cur = await conn.execute("SELECT department FROM staff WHERE id = %s", (operator_id,))
        assert (await cur.fetchone())["department"] is None
        await conn.commit()
