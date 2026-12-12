import io
import json
import os
import unittest
from contextlib import redirect_stdout
from tempfile import TemporaryDirectory
from typing import ClassVar
from unittest.mock import patch

import httpx

from gateway import create_app


class GatewayCase(unittest.IsolatedAsyncioTestCase):
    options: ClassVar[dict[str, str]] = {}

    async def asyncSetUp(self):
        self.calls = []
        self.queue = []
        self.reply = {"choices": [{"message": {"content": "summary"}}]}
        self.body = {"model": "crm-summary", "messages": [{"role": "user", "content": "private"}]}
        self.headers = {
            "Authorization": "Bearer internal-key",
            "X-GW-System": "crm",
            "X-GW-Module": "visit_summary",
            "X-GW-User": "alice",
        }

        self.db = self.enterContext(TemporaryDirectory()) + "/test.sqlite3"
        self.admin = {"Authorization": "Bearer management-key"}
        await self.start_gateway()

    async def start_gateway(self, **overrides):
        def upstream(request):
            self.calls.append(request)
            reply = self.queue.pop(0) if self.queue else self.reply
            if isinstance(reply, Exception):
                raise reply
            if isinstance(reply, httpx.Response):
                return reply
            return httpx.Response(200, json=reply)

        environment = (
            {
                "GATEWAY_DB": self.db,
                "GATEWAY_ADMIN_KEY": "management-key",
                "SECONDARY_URL": "https://backup.invalid/chat",
                "SECONDARY_MODEL": "backup",
                "SECONDARY_KEY": "backup-key",
                "GATEWAY_KEY": "internal-key",
                "UPSTREAM_KEY": "vendor-key",
                "UPSTREAM_MODEL": "deployment",
                "UPSTREAM_URL": "https://vendor.invalid/chat",
            }
            | self.options
            | overrides
        )
        with patch.dict(os.environ, {k: v for k, v in environment.items() if v is not None}, clear=True):
            self.app = app = create_app(httpx.MockTransport(upstream))
        await self.enterAsyncContext(app.router.lifespan_context(app))
        self.client = await self.enterAsyncContext(
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        )
        self.assertEqual((await self.client.get("/healthz")).status_code, 200)

    async def post(self):
        with redirect_stdout(io.StringIO()) as output:
            response = await self.client.post("/v1/chat/completions", headers=self.headers, json=self.body)
        self.event = json.loads(output.getvalue())
        self.assertEqual(response.headers["x-request-id"], self.event["request_id"])
        for value in ("private", "internal-key", "vendor-key"):
            self.assertNotIn(value, output.getvalue())
        return response

    async def admin_get(self, path):
        result = await self.client.get("/admin/" + path, headers=self.admin)
        self.assertEqual(result.status_code, 200)
        return result.json()


def sse(data):
    return httpx.Response(200, text=data, headers={"content-type": "text/event-stream; charset=utf-8"})


FIRST = ': ping\r\n\r\ndata: {"model":"deployment","choices":[{"delta":{"content":"private"}}]}\r\n\r\n'
USAGE = 'data: {"choices":[],"usage":{"prompt_tokens":3,"completion_tokens":2}}\n\n'
DONE = "data: [DONE]\n\n"


FAILOVER_OPTIONS = {
    "GATEWAY_FAILOVER": "1",
    "UPSTREAM_INPUT_CNY_PER_M": "1.25",
    "UPSTREAM_OUTPUT_CNY_PER_M": "3",
    "SECONDARY_INPUT_CNY_PER_M": "2",
    "SECONDARY_OUTPUT_CNY_PER_M": "4",
}
