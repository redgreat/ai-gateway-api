"""预警规则测试：CRUD 校验（指标×维度矩阵/对象必填）、指标窗口计算、每分钟评估（冷却去重/样本量门槛/定向推送）。"""

from __future__ import annotations

import uuid

import fakeredis.aioredis
import httpx
import pytest
import respx
from lunz.core.errors import Conflict, ValidationFailed

from app.services import alerts_service
from app.workers.alerts import compute_metric, format_rule_alert, scan_rules

pytestmark = pytest.mark.realpg

OPERATOR = "ST0000000001"
WECOM_KEY = "693f1e2a-abcd-ef01-23456789abcd"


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


@pytest.fixture()
async def sender_id(conn, operator_id):
    row = await alerts_service.create_sender(
        conn, values={"name": "运维群", "target": WECOM_KEY}, operator_id=operator_id
    )
    await conn.commit()
    return row["id"]


def mock_wecom(ok: bool = True):
    body = {"errcode": 0, "errmsg": "ok"} if ok else {"errcode": 93000, "errmsg": "invalid webhook"}
    return respx.post(url__startswith="https://qyapi.weixin.qq.com/cgi-bin/webhook/send").mock(
        return_value=httpx.Response(200, json=body)
    )


def rule_values(sender_id: str, **overrides):
    values = {
        "name": "测试规则",
        "metric": "LIMIT_HIT",
        "scope": "GLOBAL",
        "target": None,
        "window_minutes": 10,
        "threshold": 5,
        "cooldown_minutes": 30,
        "sender_ids": [sender_id],
    }
    values.update(overrides)
    return values


async def insert_log(
    conn,
    *,
    status: str,
    error_code: str | None = None,
    alias: str = "gpt-x",
    channel_id: str | None = None,
    system_code: str = "crm",
    ext: str | None = None,
    minutes_ago: float = 1,
) -> None:
    await conn.execute(
        """INSERT INTO model_call_logs
           (created_at, request_id, endpoint, is_stream, alias, status, error_code, channel_id, system_code, ext)
           VALUES (now() - make_interval(mins => %s), %s, 'chat.completions', FALSE, %s, %s, %s, %s, %s, %s::jsonb)""",
        (minutes_ago, f"req-{uuid.uuid4().hex[:12]}", alias, status, error_code, channel_id, system_code, ext),
    )


class TestRuleCrudValidation:
    async def test_count_metric_rejects_channel_scope(self, conn, operator_id, sender_id) -> None:
        """次数类指标无渠道维度（拒绝发生在选中上游之前）。"""
        with pytest.raises(ValidationFailed) as exc_info:
            await alerts_service.create_rule(
                conn,
                values=rule_values(sender_id, metric="LIMIT_HIT", scope="CHANNEL", target="ch-1"),
                operator_id=operator_id,
            )
        assert "scope" in exc_info.value.details["fields"]

    async def test_rate_metric_allows_channel_scope(self, conn, operator_id, sender_id) -> None:
        row = await alerts_service.create_rule(
            conn,
            values=rule_values(sender_id, metric="UPSTREAM_ERROR_RATE", scope="CHANNEL", target="ch-1", threshold=50),
            operator_id=operator_id,
        )
        assert row["scope"] == "CHANNEL"

    async def test_non_global_requires_target(self, conn, operator_id, sender_id) -> None:
        with pytest.raises(ValidationFailed) as exc_info:
            await alerts_service.create_rule(
                conn, values=rule_values(sender_id, scope="ALIAS", target=None), operator_id=operator_id
            )
        assert "target" in exc_info.value.details["fields"]

    async def test_empty_senders_rejected(self, conn, operator_id) -> None:
        with pytest.raises(ValidationFailed) as exc_info:
            await alerts_service.create_rule(conn, values=rule_values("x", sender_ids=[]), operator_id=operator_id)
        assert "sender_ids" in exc_info.value.details["fields"]

    async def test_missing_sender_rejected(self, conn, operator_id) -> None:
        with pytest.raises(ValidationFailed):
            await alerts_service.create_rule(
                conn, values=rule_values("11111111-1111-1111-1111-111111111111"), operator_id=operator_id
            )

    async def test_rate_threshold_range(self, conn, operator_id, sender_id) -> None:
        with pytest.raises(ValidationFailed) as exc_info:
            await alerts_service.create_rule(
                conn,
                values=rule_values(sender_id, metric="UPSTREAM_TIMEOUT_RATE", threshold=150),
                operator_id=operator_id,
            )
        assert "threshold" in exc_info.value.details["fields"]

    async def test_create_list_update_delete(self, conn, operator_id, sender_id) -> None:
        row = await alerts_service.create_rule(
            conn, values=rule_values(sender_id, name="alpha规则"), operator_id=operator_id
        )
        await conn.commit()
        assert row["metric"] == "LIMIT_HIT" and row["sender_ids"] == [sender_id]
        rows = await alerts_service.list_rules(conn, page=1, size=10, keyword="alpha")
        assert len(rows) == 1
        assert await alerts_service.count_rules(conn, keyword="alpha") == 1
        updated = await alerts_service.update_rule(
            conn, row["id"], version=row["version"], changes={"threshold": 20}, operator_id=operator_id
        )
        assert float(updated["threshold"]) == 20
        with pytest.raises(Conflict):
            await alerts_service.update_rule(
                conn, row["id"], version=row["version"], changes={"threshold": 30}, operator_id=operator_id
            )
        await alerts_service.delete_rule(conn, row["id"], operator_id=operator_id)
        cur = await conn.execute("SELECT deleted FROM alert_rules WHERE id = %s", (row["id"],))
        assert (await cur.fetchone())["deleted"] is True
        cur = await conn.execute(
            "SELECT count(*) AS n FROM admin_operation_logs WHERE resource_type = 'alert_rule' AND resource_id = %s",
            (row["id"],),
        )
        assert int((await cur.fetchone())["n"]) >= 3  # create/update/delete 各留痕

    async def test_update_merges_matrix_validation(self, conn, operator_id, sender_id) -> None:
        """编辑时按合并后结果校验——率类改次数类后若维度是 CHANNEL 必须报错。"""
        row = await alerts_service.create_rule(
            conn,
            values=rule_values(sender_id, metric="UPSTREAM_ERROR_RATE", scope="CHANNEL", target="ch-1", threshold=50),
            operator_id=operator_id,
        )
        await conn.commit()
        with pytest.raises(ValidationFailed):
            await alerts_service.update_rule(
                conn, row["id"], version=row["version"], changes={"metric": "LIMIT_HIT"}, operator_id=operator_id
            )


class TestComputeMetric:
    async def test_limit_hit_counts_and_excludes_cost(self, conn) -> None:
        await insert_log(conn, status="REJECTED_LIMIT", error_code="RATE_LIMITED", ext='{"limit_metric": "RPM"}')
        await insert_log(
            conn, status="REJECTED_LIMIT", error_code="RATE_LIMITED", ext='{"limit_metric": "CONCURRENCY"}'
        )
        await insert_log(conn, status="REJECTED_LIMIT", error_code="RATE_LIMITED", ext='{"limit_metric": "COST"}')
        await insert_log(conn, status="REJECTED_LIMIT", error_code="RATE_LIMITED")  # 无 metric（旧日志）计入限流
        await insert_log(conn, status="SUCCESS")
        await conn.commit()
        rule = {"metric": "LIMIT_HIT", "scope": "GLOBAL", "target": None, "window_minutes": 10, "threshold": 1}
        value, sample = await compute_metric(conn, rule)
        assert value == 3  # COST 一条剔除
        rule_cost = {**rule, "metric": "COST_LIMIT_HIT"}
        value_cost, _ = await compute_metric(conn, rule_cost)
        assert value_cost == 1

    async def test_circuit_hit(self, conn) -> None:
        await insert_log(conn, status="REJECTED_LIMIT", error_code="MODEL_CIRCUIT_OPEN")
        await insert_log(conn, status="REJECTED_LIMIT", error_code="RATE_LIMITED")
        await conn.commit()
        rule = {"metric": "CIRCUIT_HIT", "scope": "GLOBAL", "target": None, "window_minutes": 10, "threshold": 1}
        value, _ = await compute_metric(conn, rule)
        assert value == 1

    async def test_alert_rule_hit(self, conn) -> None:
        await insert_log(conn, status="SUCCESS", ext='{"limit_alert": {"layer": "ALIAS"}}')
        await insert_log(conn, status="SUCCESS")
        await conn.commit()
        rule = {"metric": "ALERT_RULE_HIT", "scope": "GLOBAL", "target": None, "window_minutes": 10, "threshold": 1}
        value, _ = await compute_metric(conn, rule)
        assert value == 1

    async def test_window_excludes_old_rows(self, conn) -> None:
        await insert_log(conn, status="REJECTED_LIMIT", error_code="RATE_LIMITED", minutes_ago=30)
        await conn.commit()
        rule = {"metric": "LIMIT_HIT", "scope": "GLOBAL", "target": None, "window_minutes": 10, "threshold": 1}
        value, _ = await compute_metric(conn, rule)
        assert value == 0

    async def test_scope_filters(self, conn) -> None:
        await insert_log(conn, status="REJECTED_LIMIT", error_code="RATE_LIMITED", alias="gpt-a", system_code="crm")
        await insert_log(conn, status="REJECTED_LIMIT", error_code="RATE_LIMITED", alias="gpt-b", system_code="oa")
        await conn.commit()
        base = {"metric": "LIMIT_HIT", "target": None, "window_minutes": 10, "threshold": 1}
        v_alias, _ = await compute_metric(conn, {**base, "scope": "ALIAS", "target": "gpt-a"})
        assert v_alias == 1
        v_sys, _ = await compute_metric(conn, {**base, "scope": "SYSTEM", "target": "oa"})
        assert v_sys == 1
        v_global, _ = await compute_metric(conn, {**base, "scope": "GLOBAL"})
        assert v_global == 2

    async def test_upstream_error_rate(self, conn) -> None:
        for _ in range(7):
            await insert_log(conn, status="SUCCESS")
        for _ in range(3):
            await insert_log(conn, status="UPSTREAM_ERROR", error_code="http_500")
        # 拒绝类不计入分母
        await insert_log(conn, status="REJECTED_LIMIT", error_code="RATE_LIMITED")
        await conn.commit()
        rule = {
            "metric": "UPSTREAM_ERROR_RATE",
            "scope": "GLOBAL",
            "target": None,
            "window_minutes": 10,
            "threshold": 1,
        }
        value, sample = await compute_metric(conn, rule)
        assert sample == 10 and abs(value - 30.0) < 0.01

    async def test_timeout_rate_counts_only_timeout(self, conn) -> None:
        for _ in range(8):
            await insert_log(conn, status="SUCCESS")
        await insert_log(conn, status="UPSTREAM_ERROR", error_code="timeout")
        await insert_log(conn, status="UPSTREAM_ERROR", error_code="http_500")
        await conn.commit()
        rule = {
            "metric": "UPSTREAM_TIMEOUT_RATE",
            "scope": "GLOBAL",
            "target": None,
            "window_minutes": 10,
            "threshold": 1,
        }
        value, sample = await compute_metric(conn, rule)
        assert sample == 10 and abs(value - 10.0) < 0.01

    async def test_channel_scope_filter(self, conn) -> None:
        await insert_log(conn, status="UPSTREAM_ERROR", channel_id="ch-1")
        await insert_log(conn, status="SUCCESS", channel_id="ch-2")
        await conn.commit()
        rule = {
            "metric": "UPSTREAM_ERROR_RATE",
            "scope": "CHANNEL",
            "target": "ch-1",
            "window_minutes": 10,
            "threshold": 1,
        }
        value, sample = await compute_metric(conn, rule)
        assert sample == 1 and value == 100.0


class TestScanRules:
    async def _make_rule(self, conn, operator_id, sender_id, **overrides) -> dict:
        row = await alerts_service.create_rule(
            conn, values=rule_values(sender_id, **overrides), operator_id=operator_id
        )
        return row

    @respx.mock
    async def test_triggered_sends_to_bound_senders(self, conn, operator_id, sender_id) -> None:
        mock_wecom(ok=True)
        await self._make_rule(conn, operator_id, sender_id, threshold=2)
        for _ in range(3):
            await insert_log(conn, status="REJECTED_LIMIT", error_code="RATE_LIMITED")
        await conn.commit()
        redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
        async with httpx.AsyncClient() as client:
            result = await scan_rules(conn, redis, client, key_prefix="test:")
        assert result["triggered"] == 1 and result["sent"] == 1
        cur = await conn.execute("SELECT alert_type, content FROM alert_send_logs WHERE alert_type = 'RULE_ALERT'")
        log = await cur.fetchone()
        assert log is not None and "测试规则" in log["content"] and "实测 3 次" in log["content"]

    @respx.mock
    async def test_cooldown_suppresses_repeat(self, conn, operator_id, sender_id) -> None:
        mock_wecom(ok=True)
        await self._make_rule(conn, operator_id, sender_id, threshold=1, cooldown_minutes=30)
        await insert_log(conn, status="REJECTED_LIMIT", error_code="RATE_LIMITED")
        await conn.commit()
        redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
        async with httpx.AsyncClient() as client:
            first = await scan_rules(conn, redis, client, key_prefix="test:")
            second = await scan_rules(conn, redis, client, key_prefix="test:")
        assert first["sent"] == 1
        assert second["cooldown_skip"] == 1 and second["sent"] == 0

    @respx.mock
    async def test_below_threshold_no_send(self, conn, operator_id, sender_id) -> None:
        mock_wecom(ok=True)
        await self._make_rule(conn, operator_id, sender_id, threshold=10)
        await insert_log(conn, status="REJECTED_LIMIT", error_code="RATE_LIMITED")
        await conn.commit()
        redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
        async with httpx.AsyncClient() as client:
            result = await scan_rules(conn, redis, client, key_prefix="test:")
        assert result["triggered"] == 0 and result["sent"] == 0

    @respx.mock
    async def test_rate_min_sample_skip(self, conn, operator_id, sender_id) -> None:
        """样本量 <20 的率类指标跳过评估（防小样本抖动）。"""
        mock_wecom(ok=True)
        await self._make_rule(conn, operator_id, sender_id, metric="UPSTREAM_ERROR_RATE", threshold=30, scope="GLOBAL")
        # 5 条全失败——100% 错误率但样本不足
        for _ in range(5):
            await insert_log(conn, status="UPSTREAM_ERROR")
        await conn.commit()
        redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
        async with httpx.AsyncClient() as client:
            result = await scan_rules(conn, redis, client, key_prefix="test:")
        assert result["sample_skip"] == 1 and result["sent"] == 0

    @respx.mock
    async def test_disabled_sender_skipped(self, conn, operator_id, sender_id) -> None:
        mock_wecom(ok=True)
        rule = await self._make_rule(conn, operator_id, sender_id, threshold=1)
        await insert_log(conn, status="REJECTED_LIMIT", error_code="RATE_LIMITED")
        # 规则创建后停用对象（版本从库行实况取）
        cur = await conn.execute("SELECT version FROM alert_senders WHERE id = %s", (sender_id,))
        sender_version = (await cur.fetchone())["version"]
        await alerts_service.update_sender(
            conn,
            sender_id,
            version=sender_version,
            changes={"is_enabled": False},
            operator_id=operator_id,
        )
        await conn.commit()
        redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
        async with httpx.AsyncClient() as client:
            result = await scan_rules(conn, redis, client, key_prefix="test:")
        assert result["triggered"] == 1 and result["sent"] == 0
        cur = await conn.execute("SELECT count(*) AS n FROM alert_send_logs WHERE alert_type = 'RULE_ALERT'")
        assert int((await cur.fetchone())["n"]) == 0
        assert rule["id"]

    @respx.mock
    async def test_disabled_rule_not_evaluated(self, conn, operator_id, sender_id) -> None:
        mock_wecom(ok=True)
        await self._make_rule(conn, operator_id, sender_id, threshold=1, is_enabled=False)
        await insert_log(conn, status="REJECTED_LIMIT", error_code="RATE_LIMITED")
        await conn.commit()
        redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
        async with httpx.AsyncClient() as client:
            result = await scan_rules(conn, redis, client, key_prefix="test:")
        assert result["rules"] == 0

    @respx.mock
    async def test_multi_sender_fanout(self, conn, operator_id, sender_id) -> None:
        mock_wecom(ok=True)
        sender2 = await alerts_service.create_sender(
            conn, values={"name": "值班群", "target": WECOM_KEY}, operator_id=operator_id
        )
        await self._make_rule(conn, operator_id, sender_id, threshold=1, sender_ids=[sender_id, sender2["id"]])
        await insert_log(conn, status="REJECTED_LIMIT", error_code="RATE_LIMITED")
        await conn.commit()
        redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
        async with httpx.AsyncClient() as client:
            result = await scan_rules(conn, redis, client, key_prefix="test:")
        assert result["sent"] == 2  # 每个绑定对象一条


class TestFormatContent:
    def test_count_metric_content(self) -> None:
        rule = {
            "name": "全局限流告警",
            "metric": "LIMIT_HIT",
            "scope": "ALIAS",
            "target": "gpt-4o",
            "window_minutes": 10,
            "threshold": 20,
            "cooldown_minutes": 30,
        }
        content = format_rule_alert(rule, 25, 25)
        assert "限流命中" in content and "模型·gpt-4o" in content
        assert "≥20 次" in content and "实测 25 次" in content
        assert "冷却 30 分钟" in content

    def test_rate_metric_content(self) -> None:
        rule = {
            "name": "超时告警",
            "metric": "UPSTREAM_TIMEOUT_RATE",
            "scope": "GLOBAL",
            "target": None,
            "window_minutes": 10,
            "threshold": 30,
            "cooldown_minutes": 60,
        }
        content = format_rule_alert(rule, 45.678, 100)
        assert "上游超时率" in content and "45.7%" in content and "样本 100" in content
