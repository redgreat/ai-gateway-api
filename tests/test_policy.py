import asyncio
import io
import json
import sqlite3
from contextlib import closing, redirect_stdout
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from unittest.mock import patch

import httpx

from .support import DONE, FAILOVER_OPTIONS, FIRST, USAGE, GatewayCase, sse

BASE = "/admin/policies"
CHAT = "/v1/chat/completions"
MODEL = {"scope": "model", "target": "crm-summary"}
SYSTEM = {"scope": "system", "target": "crm"}
USER = {"scope": "user", "target": "alice", "system": "crm"}
MODULE = {"scope": "module", "target": "visit_summary", "system": "crm"}
FINGERPRINT = sha256(b"internal-key").hexdigest()[:16]


class PolicyTest(GatewayCase):
    options = FAILOVER_OPTIONS | {
        "UPSTREAM_INPUT_CNY_PER_M": "10000",
        "UPSTREAM_OUTPUT_CNY_PER_M": "10000",
    }

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.clock = self.enterContext(patch("gateway.policy.now"))
        self.clock.return_value = datetime(2026, 12, 31, 23, 59, 58, tzinfo=timezone(timedelta(hours=8)))

    async def rule(self, scope, metric, limit, window="day", action="reject"):
        body = dict(scope, metric=metric, limit=limit, window=window, action=action)
        response = await self.client.post(BASE, headers=self.admin, json=body)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["id"]

    async def preview(self):
        body = {
            "model": "crm-summary",
            "system": "crm",
            "module": "visit_summary",
            "user": "alice",
            "key_fingerprint": FINGERPRINT,
        }
        response = await self.client.post(BASE + "/preview", headers=self.admin, json=body)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    async def test_admin_validation_and_audit(self):
        body = dict(SYSTEM, metric="calls", limit=2, window="day")
        for method, suffix in (("GET", ""), ("POST", ""), ("GET", "/audit"), ("POST", "/stop")):
            result = await self.client.request(method, BASE + suffix, headers=self.headers, json=body)
            self.assertEqual(result.status_code, 401)
        for invalid in (
            MODULE,
            {"target": "unknown"},
            {"action": "break"},
            {"limit": 0},
            {"scope": "key", "target": FINGERPRINT, "metric": "cost_cny", "limit": "1"},
        ):
            result = await self.client.post(BASE, headers=self.admin, json=body | invalid)
            self.assertEqual(result.status_code, 400, result.text)
        rule_id = await self.rule(SYSTEM, "calls", 2)
        duplicate = await self.client.post(BASE, headers=self.admin, json=body)
        self.assertEqual(duplicate.status_code, 409)
        path = f"{BASE}/{rule_id}"
        updated = await self.client.put(path, headers=self.admin, json=body | {"limit": 1})
        self.assertEqual(updated.status_code, 200, updated.text)
        await self.post()
        self.assertEqual((await self.post()).status_code, 429)
        deleted = await self.client.delete(path, headers=self.admin)
        self.assertTrue(deleted.is_success)
        self.assertEqual(await self.admin_get("policies"), [])
        self.assertEqual((await self.post()).status_code, 200)
        actions = {row["action"] for row in await self.admin_get("policies/audit")}
        self.assertTrue({"create", "update", "delete"} <= actions)

    async def test_preview_strictest_limit_includes_prior_calls(self):
        await self.post()
        await self.rule(SYSTEM, "calls", 2)
        await self.rule(MODULE, "calls", 9)
        before = await self.preview()
        self.assertTrue(before["allowed"])
        self.assertEqual([check["used"] for check in before["checks"]], [1, 1])
        self.assertEqual(
            before["effective"], [{"metric": "calls", "window": "day", "limit": 2, "remaining": 1}]
        )
        self.assertEqual((await self.post()).status_code, 200)
        after = await self.preview()
        self.assertFalse(after["allowed"])
        self.assertEqual({c["scope"] for c in after["checks"] if c["exceeded"]}, {"system"})
        self.assertEqual((await self.post()).status_code, 429)
        self.assertEqual(len(self.calls), 2)

    async def test_different_scopes_can_have_less_remaining_than_minimum_threshold(self):
        await self.post()
        self.headers["X-GW-Module"] = "other"
        await self.post()
        await self.post()
        await self.rule(MODULE, "calls", 3)
        await self.rule(SYSTEM, "calls", 4)
        await self.rule(MODEL, "calls", 1, action="alert")
        result = await self.preview()
        self.assertEqual(
            result["effective"], [{"metric": "calls", "window": "day", "limit": 3, "remaining": 1}]
        )
        self.assertTrue(result["allowed"])

    async def test_default_budget_per_key(self):
        await self.rule({"scope": "default"}, "rpm", 1, "minute")
        result = await self.client.post(BASE + "/preview", headers=self.admin, json={})
        self.assertEqual(result.json()["error"]["code"], "KEY_FINGERPRINT_REQUIRED")
        self.assertEqual((await self.post()).status_code, 200)
        self.assertEqual((await self.post()).status_code, 429)
        issued = await self.client.post("/admin/keys", headers=self.admin, json={"expires_at": None})
        self.headers["Authorization"] = "Bearer " + issued.json()["key"]
        self.assertEqual((await self.post()).status_code, 200)
        self.assertEqual((await self.post()).status_code, 429)

    async def test_stop_persists_without_admin_and_released_trace_is_reusable(self):
        await self.post()
        payload = dict(MODULE, reason="maintenance")
        self.assertEqual(
            (await self.client.post(BASE + "/stop", headers=self.admin, json=payload)).status_code, 200
        )
        await self.start_gateway(GATEWAY_ADMIN_KEY=None)
        self.assertEqual((await self.client.get(BASE, headers=self.admin)).status_code, 404)
        self.headers["X-GW-Trace-Id"] = "hold"
        self.assertEqual((await self.post()).status_code, 403)
        await self.start_gateway()
        self.assertEqual(await self.admin_get("policies/stops"), [payload])
        self.assertEqual(
            (await self.client.post(BASE + "/resume", headers=self.admin, json=payload)).status_code, 200
        )
        self.assertEqual((await self.post()).status_code, 200)
        self.assertEqual(len(self.calls), 2)

    async def test_legacy_call_backfill_is_once_only(self):
        legacy = self.db + ".old"
        old = {
            "model": "crm-summary",
            "attempts": [{"channel": "primary"}],
            "prompt_tokens": 2,
            "completion_tokens": 3,
            "cost_cny": "0.0000001",
            "key_fingerprint": FINGERPRINT,
        }
        with closing(sqlite3.connect(legacy)) as db, db:
            db.execute("""CREATE TABLE calls(id TEXT PRIMARY KEY, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                system TEXT, module TEXT, user TEXT, event TEXT NOT NULL)""")
            for request_id, event in [("sent", old), ("skipped", old | {"attempts": []})]:
                db.execute(
                    "INSERT INTO calls VALUES(?, '2026-12-31 15:59:58', 'crm', 'visit_summary', 'alice', ?)",
                    (request_id, json.dumps(event)),
                )
        await self.start_gateway(GATEWAY_DB=legacy)
        await self.rule(SYSTEM, "tokens", 5, "hour")
        await self.rule(MODULE, "cost_cny", "0.0000001")
        await self.start_gateway(GATEWAY_DB=legacy)
        self.assertEqual([item["used"] for item in (await self.preview())["checks"]], [5, "0.0000001"])
        self.assertEqual((await self.post()).status_code, 429)
        self.assertEqual(len(await self.admin_get("usage")), 2)
        self.assertFalse(self.calls)

    async def test_model_break_blocks_all_without_failover_until_beijing_new_month(self):
        await self.rule(MODEL, "calls", 1, "month", "break")
        await self.post()
        self.headers = {"Authorization": "Bearer internal-key", "X-GW-Trace-Id": "new-operation"}
        blocked = await self.post()
        self.assertEqual(blocked.status_code, 429)
        self.assertEqual(blocked.headers["retry-after"], "2")
        self.assertEqual(blocked.json()["error"]["code"], "QUOTA_EXCEEDED")
        self.assertEqual(len(self.calls), 1)
        self.clock.return_value += timedelta(seconds=2)
        self.assertEqual((await self.post()).status_code, 200)
        self.assertEqual([r.url.host for r in self.calls], ["vendor.invalid"] * 2)

    async def test_explicit_rate_replaces_default_and_rejected_trace_can_retry(self):
        await self.rule({"scope": "default"}, "rpm", 1, "minute")
        await self.post()
        self.headers["X-GW-Trace-Id"] = "retry"
        self.assertEqual((await self.post()).status_code, 429)
        self.assertEqual(len(await self.admin_get("usage")), 1)
        await self.rule(SYSTEM, "rpm", 2, "minute")
        self.assertEqual((await self.post()).status_code, 200)
        self.headers["X-GW-Trace-Id"] = "next"
        self.assertEqual((await self.post()).status_code, 429)
        self.clock.return_value += timedelta(seconds=2)
        self.assertEqual((await self.post()).status_code, 200)

    async def test_stream_cost_and_tokens_count_once_per_trace(self):
        await self.rule(MODEL, "tokens", 10)
        await self.rule(SYSTEM, "cost_cny", "0.10")
        self.body["stream"] = True
        self.queue = [sse(FIRST + USAGE + DONE), sse(FIRST + USAGE + DONE)]
        self.headers["X-GW-Trace-Id"] = "one"
        self.assertEqual((await self.post()).status_code, 200)
        self.assertEqual((await self.post()).status_code, 409)
        self.headers["X-GW-Trace-Id"] = "two"
        self.assertEqual((await self.post()).status_code, 200)
        checks = (await self.preview())["checks"]
        self.assertEqual(
            {c["metric"]: Decimal(c["used"]) for c in checks},
            {"tokens": Decimal(10), "cost_cny": Decimal("0.10")},
        )
        self.assertTrue(all(c["exceeded"] for c in checks))
        self.headers["X-GW-Trace-Id"] = "three"
        self.assertEqual((await self.post()).status_code, 429)
        self.assertEqual(len(self.calls), 2)

    async def test_concurrent_admission(self):
        await self.rule(SYSTEM, "calls", 2)
        with redirect_stdout(io.StringIO()):
            responses = await asyncio.gather(
                *(self.client.post(CHAT, headers=self.headers, json=self.body) for _ in range(6))
            )
        self.assertEqual(sorted(r.status_code for r in responses), [200, 200, 429, 429, 429, 429])
        self.assertEqual(len(self.calls), 2)

    async def test_alert_only(self):
        await self.rule(MODEL, "calls", 1, action="alert")
        await self.post()
        self.assertEqual((await self.post()).status_code, 200)
        self.assertTrue(self.event["policy"]["checks"][0]["exceeded"])

    async def test_stop_does_not_interrupt_stream_and_requires_manual_resume(self):
        await self.post()
        missing = await self.client.post(BASE + "/stop", headers=self.admin, json=USER)
        self.assertEqual(missing.status_code, 400)
        started, release = asyncio.Event(), asyncio.Event()

        class Slow(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield FIRST.encode()
                started.set()
                await release.wait()
                yield (USAGE + DONE).encode()

        self.queue = [httpx.Response(200, stream=Slow(), headers={"content-type": "text/event-stream"})]
        with redirect_stdout(io.StringIO()):
            async with asyncio.timeout(5), asyncio.TaskGroup() as group:
                active = group.create_task(
                    self.client.post(CHAT, headers=self.headers, json=self.body | {"stream": True})
                )
                await started.wait()
                stop = await self.client.post(
                    BASE + "/stop", headers=self.admin, json=dict(USER, reason="hold")
                )
                self.assertEqual(stop.status_code, 200, stop.text)
                self.clock.return_value += timedelta(days=1)
                blocked = await self.post()
                self.assertEqual(blocked.status_code, 403)
                self.assertEqual(blocked.json()["error"]["code"], "CALLER_STOPPED")
                self.assertFalse((await self.preview())["allowed"])
                release.set()
        self.assertTrue(active.result().text.endswith(DONE))
        self.headers["X-GW-User"] = "bob"
        self.assertEqual((await self.post()).status_code, 200)
        self.headers["X-GW-User"] = "alice"
        resume = await self.client.post(
            BASE + "/resume", headers=self.admin, json=dict(USER, reason="cleared")
        )
        self.assertEqual(resume.status_code, 200, resume.text)
        self.assertEqual((await self.post()).status_code, 200)
        actions = {row["action"] for row in await self.admin_get("policies/audit")}
        self.assertTrue({"stop", "resume"} <= actions)
