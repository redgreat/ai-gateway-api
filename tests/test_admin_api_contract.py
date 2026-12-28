"""管理面响应契约：逐个端点走真实 HTTP，校验响应能被声明的 response_model 解析，且敏感字段不外泄。

response_model 会按声明过滤字段：字段声明错了（必填却为空、类型不符）这里直接 500 暴露；
新增端点必须在此补一条用例，前端类型由同一份 OpenAPI 生成。
"""

from __future__ import annotations

import asyncio

import pytest
from lunz.core.errors import Conflict

from app.services import models_service

pytestmark = pytest.mark.realpg

SECRET_FIELDS = {"key_hash", "secret_ciphertext", "secret", "plaintext"}


@pytest.fixture()
def api(gateway_env, admin_token):
    client = gateway_env["client"]
    headers = {"Authorization": f"Bearer {admin_token}"}

    def call(method: str, path: str, expect: int = 200, **kwargs):
        resp = client.request(method, f"/api/v1/admin{path}", headers=headers, **kwargs)
        assert resp.status_code == expect, f"{method} {path} -> {resp.status_code}: {resp.text}"
        return resp.json() if resp.content else None

    return call


def assert_no_secret(body, allow: frozenset[str] = frozenset()) -> None:
    if isinstance(body, dict):
        leaked = (SECRET_FIELDS - allow) & body.keys()
        assert not leaked, f"响应泄漏敏感字段 {leaked}"
        for value in body.values():
            assert_no_secret(value, allow)
    elif isinstance(body, list):
        for item in body:
            assert_no_secret(item, allow)


def assert_page(body) -> list:
    assert set(body) == {"page", "size", "items"}
    return body["items"]


class TestAdminApiContract:
    async def test_channels(self, api, gateway_env) -> None:
        channel_id = gateway_env["channel"]["id"]
        rows = assert_page(api("GET", "/channels"))
        assert rows and "model_count" in rows[0]
        assert api("GET", "/channels/count")["total"] >= 1
        detail = api("GET", f"/channels/{channel_id}")
        assert detail["secret_fingerprint"]
        assert_no_secret(detail)
        models = api("GET", f"/channels/{channel_id}/models")["items"]
        assert models and models[0]["channel_name"] == "ch-e2e"
        result = api("POST", f"/channels/{channel_id}/test")
        assert set(result) == {"ok", "latency_ms", "error", "tested_at"}
        added = api(
            "POST",
            f"/channels/{channel_id}/models",
            201,
            json={"upstream_model": "gpt-extra", "capabilities": {"stream": True}},
        )
        updated = api(
            "PUT", f"/channels/channel-models/{added['id']}", json={"version": added["version"], "context_window": 8192}
        )
        assert updated["context_window"] == 8192
        detail = api("PUT", f"/channels/{channel_id}", json={"version": detail["version"], "remark": "契约"})
        # 已发布别名 gpt-e2e 仅此渠道一个候选：停用被拒（409），信息列出受影响别名
        rejected = api("POST", f"/channels/{channel_id}/disable", 409, json={"version": detail["version"]})
        assert "gpt-e2e" in str(rejected)
        # 补一个备用渠道候选并重新发布后，停用放行
        backup = api(
            "POST", "/channels", 201, json={"name": "ch-backup", "base_url": "https://up2.test.local", "secret": "sk-b"}
        )
        async with gateway_env["pool"].connection() as conn:
            await conn.execute("UPDATE channels SET last_test_ok = TRUE WHERE id = %s", (backup["id"],))
            await conn.commit()
        api("POST", f"/channels/{backup['id']}/activate")
        backup_model = api(
            "POST", f"/channels/{backup['id']}/models", 201, json={"upstream_model": "gpt-real-2", "capabilities": {}}
        )
        alias_id = gateway_env["alias"]["id"]
        api(
            "POST",
            f"/model-aliases/{alias_id}/routes",
            201,
            json={"channel_model_id": backup_model["id"]},
        )
        api("POST", f"/model-aliases/{alias_id}/publish")
        disabled = api("POST", f"/channels/{channel_id}/disable", json={"version": detail["version"]})
        assert disabled["admin_status"] == "DISABLED"
        assert disabled["active_alias_references"] >= 1
        created = api(
            "POST", "/channels", 201, json={"name": "ch-new", "base_url": "https://up.test.local", "secret": "sk-x"}
        )
        assert_no_secret(created)

    async def test_models(self, api, gateway_env) -> None:
        alias_id = gateway_env["alias"]["id"]
        rows = assert_page(api("GET", "/model-aliases"))
        assert rows and "route_count" in rows[0]
        assert api("GET", "/model-aliases/count")["total"] >= 1
        alias = api("GET", f"/model-aliases/{alias_id}")
        routes = api("GET", f"/model-aliases/{alias_id}/routes")["items"]
        assert routes and routes[0]["upstream_model"] == "gpt-real-1"
        revisions = api("GET", f"/model-aliases/{alias_id}/revisions")["items"]
        assert revisions and revisions[0]["candidates"][0]["upstream_model"] == "gpt-real-1"
        route = api(
            "PUT", f"/model-aliases/routes/{routes[0]['id']}", json={"version": routes[0]["version"], "weight": 50}
        )
        assert route["weight"] == 50
        # 候选链 priority：更新保存并返回，越界 422
        route = api(
            "PUT", f"/model-aliases/routes/{routes[0]['id']}", json={"version": route["version"], "priority": 2}
        )
        assert route["priority"] == 2 and route["weight"] == 50
        api("PUT", f"/model-aliases/routes/{routes[0]['id']}", 422, json={"version": route["version"], "priority": -1})
        assert api("GET", f"/model-aliases/{alias_id}/routes")["items"][0]["priority"] == 2
        alias = api("PUT", f"/model-aliases/{alias_id}", json={"version": alias["version"], "remark": "契约"})
        published = api("POST", f"/model-aliases/{alias_id}/publish", json={"version": alias["version"]})
        assert published["revision"]["revision_no"] >= 2
        for action in ("publish", "disable", "rollback"):
            body = {"version": alias["version"]}
            if action == "rollback":
                body["source_revision_id"] = revisions[-1]["id"]
            api("POST", f"/model-aliases/{alias_id}/{action}", 409, json=body)
        rolled = api(
            "POST",
            f"/model-aliases/{alias_id}/rollback",
            json={"source_revision_id": revisions[-1]["id"], "version": published["version"]},
        )
        assert rolled["revision"]["revision_no"] == published["revision"]["revision_no"] + 1
        assert rolled["revision"]["source_revision_id"] == revisions[-1]["id"]
        created = api("POST", "/model-aliases", 201, json={"alias": "gpt-contract"})
        new_route = api(
            "POST",
            f"/model-aliases/{created['id']}/routes",
            201,
            json={"channel_model_id": gateway_env["model"]["id"], "priority": 5, "weight": 20},
        )
        assert (new_route["priority"], new_route["weight"]) == (5, 20)
        disabled = api("POST", f"/model-aliases/{alias_id}/disable", json={"version": rolled["version"]})
        assert disabled["status"] == "DISABLED"

    async def test_publish_and_rollback_compete_for_same_version(self, api, gateway_env) -> None:
        alias_id = gateway_env["alias"]["id"]
        path = f"/model-aliases/{alias_id}"
        initial = api("GET", path)
        published = api("POST", path + "/publish", json={"version": initial["version"]})
        ready = asyncio.Barrier(2)

        async def submit(source_id: str | None) -> str:
            async with gateway_env["pool"].connection() as conn:
                await asyncio.wait_for(ready.wait(), timeout=5)
                try:
                    await models_service.publish_alias(
                        conn,
                        alias_id,
                        operator_id=gateway_env["operator"],
                        version=published["version"],
                        source_revision_id=source_id,
                    )
                except Conflict:
                    return "conflict"
                return "ok"

        results = await asyncio.wait_for(
            asyncio.gather(submit(None), submit(initial["current_revision_id"])), timeout=10
        )
        assert sorted(results) == ["conflict", "ok"]
        assert api("GET", path)["version"] == published["version"] + 1
        revisions = api("GET", path + "/revisions")["items"]
        assert sorted(row["revision_no"] for row in revisions) == [1, 2, 3]

    async def test_rollback_rejects_unavailable_historical_candidate(self, api, gateway_env) -> None:
        alias_id = gateway_env["alias"]["id"]
        path = f"/model-aliases/{alias_id}"
        before = api("GET", path)
        async with gateway_env["pool"].connection() as conn:
            await conn.execute(
                "UPDATE channel_models SET is_enabled = FALSE WHERE id = %s", (gateway_env["model"]["id"],)
            )
            await conn.commit()
        api(
            "POST",
            path + "/rollback",
            409,
            json={"source_revision_id": before["current_revision_id"], "version": before["version"]},
        )
        assert api("GET", path)["version"] == before["version"]
        assert len(api("GET", path + "/revisions")["items"]) == 1

    async def test_systems_and_keys(self, api, gateway_env) -> None:
        system_id = gateway_env["system"]["id"]
        rows = assert_page(api("GET", "/systems"))
        assert rows and "user_count" in rows[0]
        assert api("GET", "/systems/count")["total"] >= 1
        system = api("GET", f"/systems/{system_id}")
        assert system["required_fields"] == {"module": True, "user": True, "user_name": False, "trace_id": False}
        system = api("PUT", f"/systems/{system_id}", json={"version": system["version"], "remark": "契约"})
        system = api("POST", f"/systems/{system_id}/disable", json={"version": system["version"]})
        api("POST", f"/systems/{system_id}/enable", json={"version": system["version"]})
        assert api("GET", "/systems/modules")["items"] == []
        api("POST", "/systems", 201, json={"system_code": "erp", "name": "ERP"})

        keys = assert_page(api("GET", "/api-keys"))
        assert_no_secret(keys)
        assert api("GET", "/api-keys/count")["total"] >= 1
        created = api("POST", "/api-keys", 201, json={"name": "k2"})
        assert created["plaintext"].startswith(created["key_prefix"])
        # 签发响应内嵌复制配置片段（真实 Key 仅此一次）
        assert created["copy_config"]["has_real_key"] is True
        assert created["plaintext"] in created["copy_config"]["content"]
        assert_no_secret(created, allow=frozenset({"plaintext"}))
        snippet = api("GET", f"/api-keys/{created['id']}/copy-config")
        assert set(snippet) == {"content", "hint", "has_real_key"}
        assert snippet["has_real_key"] is False and created["plaintext"] not in snippet["content"]
        key = api("GET", f"/api-keys/{created['id']}")
        assert_no_secret(key)
        key = api("PUT", f"/api-keys/{key['id']}", json={"version": key["version"], "remark": "契约更新"})
        key = api("POST", f"/api-keys/{key['id']}/disable", json={"version": key["version"]})
        api("POST", f"/api-keys/{key['id']}/enable", json={"version": key["version"]})

    async def test_routing(self, api) -> None:
        rule = api(
            "POST",
            "/routing-rules",
            201,
            json={
                "layer": "SYSTEM",
                "target": {"system_code": "crm"},
                "metric": "RPM",
                "window_unit": "MINUTE",
                "threshold": 60,
            },
        )
        assert rule["threshold"] == 60
        rows = assert_page(api("GET", "/routing-rules"))
        assert rows and rows[0]["created_by_name"]
        assert api("GET", "/routing-rules/count")["total"] >= 1
        rule = api("PUT", f"/routing-rules/{rule['id']}", json={"version": rule["version"], "threshold": 30})
        for _ in range(50):  # 试算读运行时快照：等 NOTIFY 重载
            trial = api("GET", "/routing-rules/trial", params={"system_code": "crm"})["items"]
            if trial and trial[0]["effective"]["threshold"] == 30:
                break
            await asyncio.sleep(0.1)
        assert trial and trial[0]["effective"]["threshold"] == 30
        usage = api("POST", "/routing-rules/usage", json={"rule_ids": [rule["id"]]})["usage"]
        assert rule["id"] in usage
        kill = api(
            "POST", "/routing-kills", 201, json={"layer": "SYSTEM", "target": {"system_code": "crm"}, "reason": "演练"}
        )
        assert assert_page(api("GET", "/routing-kills"))
        assert api("GET", "/routing-kills/count")["total"] >= 1
        assert api("POST", f"/routing-kills/{kill['id']}/lift")["status"] != "ACTIVE"

    async def test_pricing(self, api, gateway_env) -> None:
        policy_id = gateway_env["price_policy"]["id"]
        rows = assert_page(api("GET", "/price-policies"))
        assert rows and "model_count" in rows[0]
        assert api("GET", "/price-policies/count")["total"] >= 1
        assert api("GET", "/price-policies/options")["items"]
        detail = api("GET", f"/price-policies/{policy_id}")
        assert detail["periods"] and detail["versions"] and detail["model_count"] >= 1
        periods = [{"day_type": "ALL", "start_min": 0, "end_min": 1440, "input_price": 1, "output_price": 2}]
        created = api("POST", "/price-policies", 201, json={"name": "契约价", "periods": periods})
        assert created["current_version_no"] is None and len(created["versions"]) == 1
        updated = api("PUT", f"/price-policies/{created['id']}", json={"version": created["version"], "remark": "r"})
        published = api("POST", f"/price-policies/{created['id']}/publish", json={"version": updated["version"]})
        assert published["status"] == "PUBLISHED"
        api("POST", f"/price-policies/{created['id']}/disable", json={"version": published["version"]})

    async def test_staff_and_me(self, api, gateway_env) -> None:
        rows = assert_page(api("GET", "/staff"))
        assert rows and rows[0]["zr_employee_no"] == "ZR00000001"
        # 无 UCS 绑定的账号：部门标记为已同步无部门（空串），不再反复查用户中心
        assert rows[0]["department"] == ""
        assert api("GET", "/staff/count")["total"] >= 1
        staff = api("GET", f"/staff/{gateway_env['operator']}")
        assert staff["status"] == "ACTIVE" and staff["department"] == ""
        me = api("GET", "/me")
        assert me["staff_id"] == gateway_env["operator"] and "channel:edit" in me["widgets"]
        logs = assert_page(api("GET", "/operation-logs"))
        assert logs and logs[0]["action"]
        assert api("GET", "/operation-logs/count")["total"] >= 1

    async def test_staff_department_synced_from_ucs(self, api, gateway_env) -> None:
        pool = gateway_env["pool"]
        async with pool.connection() as conn:
            await conn.execute(
                """INSERT INTO identity_bindings (staff_id, provider, external_id, external_login)
                   VALUES (%s, 'UCS', 'u-dept-1', 'ZR00000001')""",
                (gateway_env["operator"],),
            )
            await conn.commit()
        rows = assert_page(api("GET", "/staff"))
        assert rows[0]["department"] == "研发中心"
        async with pool.connection() as conn:
            cur = await conn.execute("SELECT department FROM staff WHERE id = %s", (gateway_env["operator"],))
            assert (await cur.fetchone())["department"] == "研发中心"
        assert api("GET", f"/staff/{gateway_env['operator']}")["department"] == "研发中心"

    async def test_dicts_and_settings(self, api) -> None:
        dict_type = api("POST", "/dict-types", 201, json={"type_code": "contract_kind", "type_name": "契约"})
        rows = assert_page(api("GET", "/dict-types", params={"keyword": "contract_kind"}))
        assert rows[0]["item_count"] == 0
        assert api("GET", "/dict-types/count")["total"] >= 1
        api(
            "PUT",
            "/dict-types/contract_kind",
            json={"version": dict_type["version"], "type_name": "契约2", "status": "ACTIVE"},
        )
        item = api("POST", "/dict-types/contract_kind/items", 201, json={"item_value": "A", "item_label": "甲"})
        assert api("GET", "/dict-types/contract_kind/items")["items"][0]["item_value"] == "A"
        enabled = api("GET", "/dict-items/enabled", params={"type_code": "contract_kind"})["items"]
        assert enabled == [{"item_value": "A", "item_label": "甲", "sort": 0}]
        api(
            "PUT",
            f"/dict-items/{item['id']}",
            json={"version": item["version"], "item_label": "乙", "status": "ACTIVE"},
        )

        secret = api(
            "POST",
            "/settings",
            201,
            json={
                "setting_key": "contract.token",
                "value": "s3cr3t",
                "value_type": "string",
                "setting_name": "令牌",
                "is_secret": True,
            },
        )
        assert secret["setting_value"] == "__configured__" and secret["configured"] is True
        listing = api("GET", "/settings")
        assert listing["total"] == len(listing["items"])
        assert api("PUT", "/settings/contract.token", json={"value": "n3w"})["configured"] is True

    async def test_alerts(self, api) -> None:
        sender = api(
            "POST",
            "/alert-senders",
            201,
            json={
                "name": "契约群",
                "target": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=693f1e2a-abcd-ef01-23456789abcd",
            },
        )
        # 完整 webhook 地址自动提取 key 落库
        assert sender["target"] == "693f1e2a-abcd-ef01-23456789abcd"
        assert_no_secret(sender)
        rows = assert_page(api("GET", "/alert-senders"))
        assert rows and rows[0]["channel_type"] == "WECOM_GROUP"
        assert api("GET", "/alert-senders/count")["total"] >= 1
        updated = api(
            "PUT",
            f"/alert-senders/{sender['id']}",
            json={"version": sender["version"], "name": "契约群2", "is_enabled": True},
        )
        assert updated["name"] == "契约群2"
        # 测试发送：响应形态固定 {ok, response}（出站真伪由服务层测试覆盖）
        result = api("POST", f"/alert-senders/{sender['id']}/test")
        assert set(result) == {"ok", "response"}
        logs = assert_page(api("GET", "/alert-logs", params={"alert_type": "TEST_SEND"}))
        assert logs and logs[0]["sender_name"] == "契约群2"
        assert api("GET", "/alert-logs/count", params={"alert_type": "TEST_SEND"})["total"] >= 1
        api("DELETE", f"/alert-senders/{sender['id']}", 204)

    async def test_alert_rules(self, api) -> None:
        sender = api(
            "POST", "/alert-senders", 201, json={"name": "规则契约群", "target": "693f1e2a-abcd-ef01-23456789abcd"}
        )
        rule = api(
            "POST",
            "/alert-rules",
            201,
            json={
                "name": "契约限流告警",
                "metric": "LIMIT_HIT",
                "scope": "GLOBAL",
                "threshold": 20,
                "sender_ids": [sender["id"]],
            },
        )
        assert rule["metric"] == "LIMIT_HIT" and rule["sender_ids"] == [sender["id"]]
        # 兼容矩阵：次数类指标不允许渠道维度
        bad = api(
            "POST",
            "/alert-rules",
            422,
            json={
                "name": "错维度",
                "metric": "COST_LIMIT_HIT",
                "scope": "CHANNEL",
                "target": "ch-x",
                "threshold": 5,
                "sender_ids": [sender["id"]],
            },
        )
        assert bad["error"]["code"] == "VALIDATION_FAILED"
        rows = assert_page(api("GET", "/alert-rules"))
        assert rows and rows[0]["name"] == "契约限流告警"
        assert api("GET", "/alert-rules/count")["total"] >= 1
        detail = api("GET", f"/alert-rules/{rule['id']}")
        assert detail["cooldown_minutes"] == 30
        updated = api(
            "PUT",
            f"/alert-rules/{rule['id']}",
            json={"version": rule["version"], "threshold": 50, "is_enabled": False},
        )
        assert float(updated["threshold"]) == 50 and updated["is_enabled"] is False
        api("DELETE", f"/alert-rules/{rule['id']}", 204)
        api("DELETE", f"/alert-senders/{sender['id']}", 204)

    async def test_monitor_and_ucs_meta(self, api) -> None:
        snap = api("GET", "/monitor/system")
        assert snap["dependencies"]["postgres"]["ok"] is True
        assert snap["snapshot"]["loaded"] is True
        assert api("GET", "/ucs-meta")["application_id"] == "menus"
