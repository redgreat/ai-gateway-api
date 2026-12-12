import asyncio
from contextlib import closing

import httpx

from gateway.storage import Store

from .support import FAILOVER_OPTIONS, GatewayCase


class BillingTest(GatewayCase):
    options = FAILOVER_OPTIONS

    async def asyncSetUp(self):
        await super().asyncSetUp()
        # SQLite uses UTC for created_at. Use the database clock to select the matching Beijing month.
        with closing(Store(self.db).connect()) as db:
            self.period = db.execute("SELECT strftime('%Y-%m','now','+8 hours')").fetchone()[0]
        self.path = "/admin/billing/primary/" + self.period
        self.reply["usage"] = {"prompt_tokens": 3, "completion_tokens": 2}
        self.reply["id"] = "upstream-a"
        self.bill = {
            "currency": "CNY",
            "recharge_cny": "100.00",
            "lines": [
                {"row_id": "out", "upstream_request_id": "upstream-a", "amount_cny": "0.000006"},
                {"row_id": "in", "upstream_request_id": "upstream-a", "amount_cny": "0.00000375"},
            ],
        }

    async def upload(self):
        response = await self.client.put(self.path, headers=self.admin, json=self.bill)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    async def close(self, report, **fields):
        return await self.client.post(
            self.path + "/close", headers=self.admin, json={"review_id": report["review_id"], **fields}
        )

    async def test_idempotent_import_and_close(self):
        await self.post()
        report = await self.upload()
        self.assertEqual(report["status"], "aligned")
        self.assertEqual(report["consumption_cny"], "0.00000975")
        self.assertEqual(report["estimated_cny"], "0.00000975")
        self.assertEqual(report["calls"][0]["status"], "matched")
        self.assertEqual(report["lines"][0]["request_id"], self.event["request_id"])
        self.bill["lines"].reverse()
        self.bill["recharge_cny"] = "100"
        self.assertEqual(await self.upload(), report)
        closed = (await self.close(report)).json()
        self.assertEqual(closed["status"], "closed")
        self.assertEqual(closed["settled_cny"], "0.00000975")
        self.assertEqual((await self.close(report)).json(), closed)
        self.assertEqual(await self.upload(), closed)
        self.bill["lines"][0]["amount_cny"] = "10"
        changed = await self.client.put(self.path, headers=self.admin, json=self.bill)
        self.assertEqual(changed.status_code, 409)
        self.assertEqual(changed.json()["error"]["code"], "BILL_CLOSED")
        self.assertEqual((await self.client.get(self.path, headers=self.admin)).json(), closed)
        rows = await self.admin_get("billing?channel=primary&period=" + self.period)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["settled_cny"], "0.00000975")
        self.assertNotIn("lines", rows[0])

    async def test_replace_and_differences(self):
        await self.post()
        self.bill["lines"][0].update(amount_cny="1.2", tax_cny="0.03", discount_cny="0.05")
        first = await self.upload()
        self.assertEqual(first["calls"][0]["status"], "difference")
        self.assertEqual(first["difference_cny"], "1.19999400")
        self.bill["lines"] = [{"row_id": "unmatched", "amount_cny": "2"}]
        second = await self.upload()
        self.assertEqual(second["consumption_cny"], "2")
        self.assertEqual(second["unmatched_lines"], 1)
        self.assertEqual(second["calls"][0]["status"], "unbilled")
        self.assertEqual(
            (await self.close(first, reason="reviewed")).json()["error"]["code"], "REVIEW_CHANGED"
        )
        self.assertEqual((await self.close(second)).json()["error"]["code"], "CONFIRMATION_REASON_REQUIRED")
        confirmed = (await self.close(second, reason="manual review")).json()
        self.assertEqual(confirmed["reason"], "manual review")
        self.assertEqual(confirmed["settled_cny"], "2")
        self.assertEqual((await self.admin_get("usage"))[0]["cost_cny"], "0.00000975")

    async def test_late_calls_and_ambiguous_ids(self):
        first = await self.upload()
        self.assertEqual(first["unmatched_lines"], 2)
        await self.post()
        self.assertEqual((await self.close(first, reason="stale")).status_code, 409)
        self.assertEqual((await self.upload())["status"], "aligned")
        await self.post()
        ambiguous = await self.upload()
        self.assertEqual(ambiguous["status"], "pending")
        self.assertEqual(ambiguous["unmatched_lines"], 2)
        self.assertEqual(ambiguous["estimated_cny"], "0.00001950")

    async def test_failover_and_missing_usage(self):
        self.queue = [
            httpx.Response(503, headers={"x-request-id": "failed"}),
            httpx.Response(
                200, headers={"x-request-id": "backup-id"}, json={"choices": [{"message": {"content": "ok"}}]}
            ),
        ]
        await self.post()
        self.bill["lines"] = [{"row_id": "r1", "amount_cny": "0", "upstream_request_id": "failed"}]
        self.assertEqual((await self.upload())["calls"][0]["status"], "matched")
        self.path = self.path.replace("primary", "secondary")
        self.bill["lines"][0]["upstream_request_id"] = "backup-id"
        report = await self.upload()
        self.assertEqual(report["calls"][0]["status"], "pending")
        self.assertEqual(report["unmatched_lines"], 0)
        self.assertEqual((await self.close(report)).status_code, 409)
        self.assertEqual(len(await self.admin_get("billing")), 2)

    async def test_invalid_import_and_auth(self):
        for verb, path in (("GET", "/admin/billing"), ("PUT", self.path), ("POST", self.path + "/close")):
            response = await self.client.request(verb, path, headers=self.headers, json=self.bill)
            self.assertEqual(response.status_code, 401)
        for invalid in (
            {"currency": "USD"},
            {"recharge_cny": "-1"},
            {"lines": self.bill["lines"] * 2},
            {"lines": [{"row_id": "bad", "amount_cny": 1.5}]},
        ):
            response = await self.client.put(self.path, headers=self.admin, json=self.bill | invalid)
            self.assertEqual(response.status_code, 400)
        self.assertEqual(await self.admin_get("billing"), [])
        self.assertEqual(
            (await self.client.get("/admin/billing/primary/2026-13", headers=self.admin)).status_code, 400
        )

    async def test_parallel_import_and_close(self):
        await self.post()
        uploads = await asyncio.gather(*(self.upload() for _ in range(4)))
        self.assertTrue(all(row == uploads[0] for row in uploads))
        results = await asyncio.gather(*(self.close(row) for row in uploads))
        self.assertTrue(all(r.status_code == 200 and r.json() == results[0].json() for r in results))
        (report,) = await self.admin_get("billing")
        self.assertEqual(report["settled_cny"], "0.00000975")

    async def test_beijing_period_boundary(self):
        for timestamp in ("2026-12-31 15:59:59", "2026-12-31 16:00:00", "2027-01-31 16:00:00"):
            await self.post()
            with closing(Store(self.db).connect()) as db, db:
                db.execute("UPDATE calls SET created_at=? WHERE id=?", (timestamp, self.event["request_id"]))
        for month in ("2026-12", "2027-01", "2027-02"):
            self.path = "/admin/billing/primary/" + month
            report = await self.upload()
            self.assertEqual(report["status"], "aligned")
            self.assertEqual(len(report["calls"]), 1)
