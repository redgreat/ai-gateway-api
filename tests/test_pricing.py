"""价格策略与成本计量：状态机、版本冻结、调用成本入日志、COST 限流、取最严语义、试算。"""

from __future__ import annotations

import asyncio

import pytest
import respx
from conftest import CHAT_PAYLOAD, CHAT_RESPONSE, UPSTREAM_BASE, invoke_headers, make_published_price_policy, wait_sink
from httpx import Response
from lunz.core.errors import BadRequest, Conflict

from app.services import models_service, pricing_service, routing_service

pytestmark = pytest.mark.realpg

PEAK_PERIODS = [
    {"day_type": "ALL", "start_min": 0, "end_min": 720, "input_price": 10.0, "output_price": 30.0},
    {"day_type": "ALL", "start_min": 720, "end_min": 1440, "input_price": 20.0, "output_price": 60.0},
]


@pytest.fixture()
async def conn(db_pool, migrated_dsn):
    async with db_pool.connection() as connection:
        yield connection


@pytest.fixture()
async def operator_id(conn):
    cur = await conn.execute("INSERT INTO staff (zr_employee_no, name) VALUES ('ZR00000001', 'op') RETURNING id")
    row = await cur.fetchone()
    await conn.commit()
    return row["id"]


class TestPricePolicyStateMachine:
    async def test_create_draft_then_publish(self, conn, operator_id) -> None:
        policy = await pricing_service.create_policy(
            conn, values={"name": "测试计价", "periods": PEAK_PERIODS}, operator_id=operator_id
        )
        assert policy["status"] == "DRAFT"
        published = await pricing_service.publish_policy(conn, str(policy["id"]), version=0, operator_id=operator_id)
        assert published["status"] == "PUBLISHED"
        assert published["current_version_id"] is not None
        assert published["current_version_no"] == 1

    async def test_invalid_periods_rejected(self, conn, operator_id) -> None:
        from lunz.core.errors import ValidationFailed

        with pytest.raises(ValidationFailed):
            await pricing_service.create_policy(
                conn,
                values={
                    "name": "坏网格",
                    "periods": [
                        {"day_type": "ALL", "start_min": 0, "end_min": 100, "input_price": 1, "output_price": 1}
                    ],
                },
                operator_id=operator_id,
            )

    async def test_edit_published_creates_new_version(self, conn, operator_id) -> None:
        """已发布改价生成新版本，历史版本冻结（版本号递增 + 生效指针切换）。"""
        policy = await make_published_price_policy(conn, operator_id, name="改价测试")
        first_version = policy["current_version_id"]
        cheaper = [dict(row, input_price=1.0, output_price=3.0) for row in PEAK_PERIODS]
        updated = await pricing_service.update_policy(
            conn, str(policy["id"]), version=policy["version"], changes={"periods": cheaper}, operator_id=operator_id
        )
        assert updated["current_version_no"] == 2
        assert updated["current_version_id"] != first_version
        # 历史版本仍在（冻结）
        versions = [v["version_no"] for v in updated["versions"]]
        assert sorted(versions) == [1, 2]

    async def test_edit_draft_rewrites_in_place(self, conn, operator_id) -> None:
        policy = await pricing_service.create_policy(
            conn, values={"name": "草稿改价", "periods": PEAK_PERIODS}, operator_id=operator_id
        )
        updated = await pricing_service.update_policy(
            conn, str(policy["id"]), version=0, changes={"periods": PEAK_PERIODS}, operator_id=operator_id
        )
        assert len(updated["versions"]) == 1  # 草稿不增版本

    async def test_disable_blocked_when_model_using(self, conn, operator_id) -> None:
        policy = await make_published_price_policy(conn, operator_id, name="占用停用测试")
        for name in ("use-policy-model-b", "use-policy-model"):
            await models_service.create_alias(
                conn,
                values={"alias": name, "modality": "CHAT", "price_policy_id": policy["id"]},
                operator_id=operator_id,
            )
        with pytest.raises(Conflict, match="有模型") as exc_info:
            await pricing_service.disable_policy(
                conn, str(policy["id"]), version=policy["version"], operator_id=operator_id
            )
        # 错误信息列出绑定的模型别名名称（按名排序）
        assert "use-policy-model、use-policy-model-b" in str(exc_info.value)

    async def test_draft_policy_not_selectable(self, conn, operator_id) -> None:
        policy = await pricing_service.create_policy(
            conn, values={"name": "草稿不可选", "periods": PEAK_PERIODS}, operator_id=operator_id
        )
        with pytest.raises(BadRequest, match="已发布"):
            await models_service.create_alias(
                conn,
                values={"alias": "draft-policy-model", "modality": "CHAT", "price_policy_id": policy["id"]},
                operator_id=operator_id,
            )

    async def test_double_publish_rejected(self, conn, operator_id) -> None:
        policy = await make_published_price_policy(conn, operator_id, name="重复发布测试")
        with pytest.raises(Conflict):
            await pricing_service.publish_policy(
                conn, str(policy["id"]), version=policy["version"], operator_id=operator_id
            )


class TestCostInInvoke:
    async def test_success_call_priced_in_log(self, gateway_env) -> None:
        """成功调用：成本按版本单价入日志（ALL 档 input 10 output 30 元/百万；用量 10+5）。"""
        client = gateway_env["client"]
        with respx.mock:
            respx.post(f"{UPSTREAM_BASE}/v1/chat/completions").mock(return_value=Response(200, json=CHAT_RESPONSE))
            resp = client.post(
                "/v1/chat/completions", json=CHAT_PAYLOAD, headers=invoke_headers(gateway_env["key"]["plaintext"])
            )
        assert resp.status_code == 200, resp.text
        await wait_sink(client)
        async with gateway_env["pool"].connection() as conn:
            cur = await conn.execute(
                "SELECT total_cost, input_cost, output_cost, cost_status, price_version_id "
                "FROM model_call_logs WHERE alias = 'gpt-e2e' ORDER BY created_at DESC LIMIT 1"
            )
            row = await cur.fetchone()
        assert row is not None, "日志未落库"
        assert row["cost_status"] == "PRICED"
        assert row["price_version_id"] is not None
        # input: 10/1M * 10 = 0.0001；output: 5/1M * 30 = 0.00015；total 0.00025
        assert float(row["input_cost"]) == pytest.approx(0.0001, abs=1e-8)
        assert float(row["output_cost"]) == pytest.approx(0.00015, abs=1e-8)
        assert float(row["total_cost"]) == pytest.approx(0.00025, abs=1e-8)

    async def test_cost_rate_limit_rejects_after_threshold(self, gateway_env) -> None:
        """COST 限流：费用后置累加，达到阈值后下一个请求 429（req6）。"""
        pool = gateway_env["pool"]
        async with pool.connection() as conn:
            await routing_service.create_rule(
                conn,
                values={
                    "layer": "SYSTEM",
                    "target": {"system_code": "crm"},
                    "metric": "COST",
                    "window_unit": "DAY",
                    "threshold": 0.0002,  # 单次调用成本 0.00025：第一次放行并累计后超额
                    "action": "REJECT",
                },
                operator_id=gateway_env["operator"],
            )
            await conn.commit()
        await asyncio.sleep(1.0)

        client = gateway_env["client"]
        statuses = []
        with respx.mock:
            respx.post(f"{UPSTREAM_BASE}/v1/chat/completions").mock(return_value=Response(200, json=CHAT_RESPONSE))
            for _ in range(3):
                resp = client.post(
                    "/v1/chat/completions", json=CHAT_PAYLOAD, headers=invoke_headers(gateway_env["key"]["plaintext"])
                )
                statuses.append(resp.status_code)
        # 第一次 200（成本 0.00025 入账）→ 之后达到阈值被拒
        assert statuses[0] == 200, statuses
        assert 429 in statuses[1:], statuses
        # 429 的 details 标明 COST 指标
        assert resp.json()["error"]["details"]["metric"] == "COST"


class TestStrictestRules:
    async def test_multiple_layers_all_enforced(self, gateway_env) -> None:
        """取最严语义：系统层 100/min 与模块层 2/min 同组合并存时，严者生效（任一超限即拒）。"""
        pool = gateway_env["pool"]
        async with pool.connection() as conn:
            await routing_service.create_rule(
                conn,
                values={
                    "layer": "SYSTEM",
                    "target": {"system_code": "crm"},
                    "metric": "RPM",
                    "window_unit": "MINUTE",
                    "threshold": 100,
                    "action": "REJECT",
                },
                operator_id=gateway_env["operator"],
            )
            await routing_service.create_rule(
                conn,
                values={
                    "layer": "MODULE",
                    "target": {"system_code": "crm", "module": "visit"},
                    "metric": "RPM",
                    "window_unit": "MINUTE",
                    "threshold": 2,
                    "action": "REJECT",
                },
                operator_id=gateway_env["operator"],
            )
            await conn.commit()
        await asyncio.sleep(1.0)

        client = gateway_env["client"]
        headers = invoke_headers(gateway_env["key"]["plaintext"])
        headers["X-GW-Module"] = "visit"
        statuses = []
        with respx.mock:
            respx.post(f"{UPSTREAM_BASE}/v1/chat/completions").mock(return_value=Response(200, json=CHAT_RESPONSE))
            for _ in range(4):
                resp = client.post("/v1/chat/completions", json=CHAT_PAYLOAD, headers=headers)
                statuses.append(resp.status_code)
        # 模块层 2/min 更严：第 3 次起被拒——修复前只评估最高优先级层（可能漏掉严层）
        assert statuses[:2] == [200, 200], statuses
        assert statuses[2] == 429, statuses

    async def test_default_fallback_only_when_no_rule(self, gateway_env) -> None:
        """GLOBAL_DEFAULT 兜底：无层级规则命中时生效；有层级规则时不叠加。"""
        pool = gateway_env["pool"]
        async with pool.connection() as conn:
            await routing_service.create_rule(
                conn,
                values={
                    "layer": "GLOBAL_DEFAULT",
                    "target": {},
                    "metric": "RPM",
                    "window_unit": "MINUTE",
                    "threshold": 2,
                    "action": "REJECT",
                },
                operator_id=gateway_env["operator"],
            )
            await conn.commit()
        await asyncio.sleep(1.0)

        client = gateway_env["client"]
        statuses = []
        with respx.mock:
            respx.post(f"{UPSTREAM_BASE}/v1/chat/completions").mock(return_value=Response(200, json=CHAT_RESPONSE))
            for _ in range(3):
                resp = client.post(
                    "/v1/chat/completions", json=CHAT_PAYLOAD, headers=invoke_headers(gateway_env["key"]["plaintext"])
                )
                statuses.append(resp.status_code)
        assert statuses[:2] == [200, 200], statuses
        assert statuses[2] == 429, statuses


class TestTrialCalc:
    async def test_trial_returns_layered_rules(self, gateway_env) -> None:
        pool = gateway_env["pool"]
        async with pool.connection() as conn:
            await routing_service.create_rule(
                conn,
                values={
                    "layer": "SYSTEM",
                    "target": {"system_code": "crm"},
                    "metric": "RPM",
                    "window_unit": "MINUTE",
                    "threshold": 50,
                    "action": "REJECT",
                },
                operator_id=gateway_env["operator"],
            )
            await routing_service.create_rule(
                conn,
                values={
                    "layer": "GLOBAL_DEFAULT",
                    "target": {},
                    "metric": "RPM",
                    "window_unit": "MINUTE",
                    "threshold": 60,
                    "action": "REJECT",
                },
                operator_id=gateway_env["operator"],
            )
            await conn.commit()
        await asyncio.sleep(1.0)

        state = gateway_env["client"].app.state.aigw
        items = await routing_service.trial_calc(
            state.snapshot, state.pipeline.limiter, alias="gpt-e2e", system_code="crm"
        )
        rpm_items = [item for item in items if item["metric"] == "RPM"]
        assert len(rpm_items) == 1
        item = rpm_items[0]
        # 系统层命中后默认层不叠加；生效取最严
        assert item["effective"]["layer"] == "SYSTEM"
        assert item["effective"]["threshold"] == 50
        assert all(not row["is_default"] for row in item["rules"])
        # 无系统维度时默认兜底
        items = await routing_service.trial_calc(
            state.snapshot, state.pipeline.limiter, alias="gpt-e2e", system_code="other"
        )
        rpm_items = [item for item in items if item["metric"] == "RPM"]
        assert rpm_items[0]["effective"]["layer"] == "GLOBAL_DEFAULT"
        assert rpm_items[0]["effective"]["threshold"] == 60
