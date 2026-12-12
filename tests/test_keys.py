import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from .support import GatewayCase


class ManagedKeyTest(GatewayCase):
    async def issue(self, **spec):
        response = await self.client.post(
            "/admin/keys", headers=self.admin, json={"expires_at": None, **spec}
        )
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        return response.json()

    async def test_lifecycle(self):
        expiry = datetime.now(UTC) + timedelta(days=3)
        original = await self.issue(expires_at=expiry.isoformat(), allowed_ips=["127.0.0.0/8"])
        self.headers["Authorization"] = "Bearer " + original["key"]
        self.assertEqual((await self.post()).status_code, 200)
        fp = original["fingerprint"]
        self.assertEqual(self.event["key_fingerprint"], fp)
        self.assertNotIn(original["key"].encode(), await asyncio.to_thread(Path(self.db).read_bytes))
        self.assertNotIn(original["key"], str(await self.admin_get("keys")))
        new = (await self.client.post(f"/admin/keys/{fp}/rotate", headers=self.admin)).json()
        self.assertEqual((await self.post()).status_code, 401)
        self.headers["Authorization"] = "Bearer " + new["key"]
        self.assertEqual((await self.post()).status_code, 200)
        active, old = await self.admin_get("keys")
        self.assertEqual(active["allowed_ips"], ["127.0.0.0/8"])
        self.assertEqual(active["expires_at"], old["expires_at"])
        self.assertTrue(active["expiring_soon"])
        self.assertEqual(old["status"], "revoked")
        self.assertEqual(len(await self.admin_get("usage?fingerprint=" + fp)), 1)
        path = "/admin/keys/" + new["fingerprint"]
        self.assertEqual((await self.client.post(path + "/revoke", headers=self.admin)).status_code, 200)
        self.assertEqual((await self.post()).status_code, 401)
        self.assertEqual((await self.client.post(path + "/rotate", headers=self.admin)).status_code, 409)
        self.assertEqual(len(self.calls), 2)

    async def test_ip_and_expiry(self):
        denied = await self.issue(allowed_ips=["192.0.2.0/24"])
        self.headers.update({"Authorization": "Bearer " + denied["key"], "X-Forwarded-For": "192.0.2.5"})
        self.assertEqual((await self.post()).status_code, 401)
        expiry = datetime.now(UTC) + timedelta(days=1)
        key = await self.issue(expires_at=expiry.isoformat())
        self.headers["Authorization"] = "Bearer " + key["key"]
        with patch("gateway.storage.time", return_value=expiry.timestamp()):
            self.assertEqual((await self.post()).status_code, 401)
        self.assertFalse(self.calls)

    async def test_reject_invalid(self):
        for payload in (
            {},
            {"expires_at": "2001-01-01T00:00:00Z"},
            {"expires_at": None, "allowed_ips": ["bad"]},
        ):
            result = await self.client.post("/admin/keys", headers=self.admin, json=payload)
            self.assertEqual(result.status_code, 400)
        response = await self.client.post("/admin/keys", headers=self.headers, json={"expires_at": None})
        self.assertEqual(response.status_code, 401)
        self.assertFalse(await self.admin_get("keys"))

    async def test_restart_without_legacy_key(self):
        issued = await self.issue()
        await self.start_gateway(GATEWAY_KEY=None)
        self.assertEqual((await self.post()).status_code, 401)
        self.headers["Authorization"] = "Bearer " + issued["key"]
        self.assertEqual((await self.post()).status_code, 200)
