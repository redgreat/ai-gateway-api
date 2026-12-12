import json

import httpx

from gateway.storage import Store

from .support import GatewayCase


class GatewayTest(GatewayCase):
    async def test_forward(self):
        self.reply["usage"] = {"prompt_tokens": 4, "completion_tokens": 2}
        self.assertEqual((await self.post()).json()["model"], "crm-summary")
        (request,) = self.calls
        self.assertEqual(request.headers["authorization"], "Bearer vendor-key")
        self.assertFalse(any(k.startswith("x-gw-") for k in request.headers))
        self.assertEqual(json.loads(request.content)["model"], "deployment")
        self.assertEqual(self.event["prompt_tokens"], 4)
        self.assertEqual(self.event["user"], "alice")
        self.assertEqual(self.event["cost_status"], "pending")
        self.assertNotIn("cost_cny", self.event)

    async def test_direct(self):
        self.headers = {"Authorization": "Bearer internal-key"}
        self.assertEqual((await self.post()).status_code, 200)
        self.assertEqual(self.event["metering"], "pending")

    async def test_reject_before_forward(self):
        self.body["stream"] = "invalid"
        self.assertEqual((await self.post()).status_code, 400)
        self.body.update(stream=False, model="unknown")
        self.assertEqual((await self.post()).status_code, 404)
        del self.headers["X-GW-User"]
        self.assertEqual((await self.post()).json()["error"]["code"], "SOURCE_FIELD_REQUIRED")
        self.headers.clear()
        self.assertEqual((await self.post()).status_code, 401)
        self.assertFalse(self.calls)

    async def test_upstream_errors(self):
        self.reply = {}
        self.assertEqual((await self.post()).status_code, 502)
        self.reply = httpx.ReadTimeout("timeout")
        self.assertEqual((await self.post()).status_code, 504)
        self.assertEqual(len(self.calls), 2)

    async def test_switch_and_rollback(self):
        await self.post()
        for _ in range(2):
            result = await self.client.post("/admin/routes/secondary", headers=self.admin)
            self.assertEqual(result.json()["version"], 2)
        await self.post()
        self.assertEqual(self.calls[-1].headers["authorization"], "Bearer backup-key")
        self.assertEqual(json.loads(self.calls[-1].content)["model"], "backup")
        self.assertEqual(Store(self.db).history()[0]["channel"], "secondary")
        result = await self.client.post("/admin/rollback/1", headers=self.admin)
        self.assertEqual(result.json()["version"], 3)
        await self.post()
        self.assertEqual(
            [r.url.host for r in self.calls], ["vendor.invalid", "backup.invalid", "vendor.invalid"]
        )
        rows = (
            await self.client.get(
                "/admin/usage?system=crm&module=visit_summary&user=alice", headers=self.admin
            )
        ).json()
        self.assertEqual([row["route_version"] for row in rows], [3, 2, 1])
        self.assertNotIn("private", str(rows))
        self.assertEqual((await self.client.get("/admin/usage?user=bob", headers=self.admin)).json(), [])

    async def test_management_auth(self):
        for path in ("/admin/usage", "/admin/routes", "/admin/keys", "/admin/costs"):
            self.assertEqual((await self.client.get(path, headers=self.headers)).status_code, 401)
        self.assertEqual(
            (await self.client.post("/admin/routes/secondary", headers=self.headers)).status_code, 401
        )
        self.assertEqual(
            (await self.client.post("/admin/routes/unknown", headers=self.admin)).status_code, 404
        )
        self.assertEqual((await self.client.post("/admin/rollback/55", headers=self.admin)).status_code, 404)
        self.headers = self.admin
        self.assertEqual((await self.post()).status_code, 401)
        self.assertFalse(self.calls)

    async def test_changed_config(self):
        Store(self.db).publish("primary", "old-config")
        self.assertEqual((await self.post()).status_code, 503)
        self.assertEqual((await self.client.post("/admin/rollback/2", headers=self.admin)).status_code, 409)
        self.assertFalse(self.calls)

    async def test_usage_failure(self):
        self.reply = httpx.ReadTimeout("timeout")
        await self.post()
        (row,) = (await self.client.get("/admin/usage", headers=self.admin)).json()
        self.assertEqual(row["status"], 504)
        self.assertEqual(row["metering"], "pending")
