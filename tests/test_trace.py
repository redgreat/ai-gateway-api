import asyncio
import io
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import httpx

from .support import FIRST, GatewayCase


class TraceTest(GatewayCase):
    async def test_retry_and_mismatch(self):
        self.headers["X-GW-Trace-Id"] = "visit-1"
        first = await self.post()
        self.body["stream"] = False
        repeat = await self.post()
        self.assertEqual(repeat.status_code, 409)
        self.assertEqual(repeat.json()["error"]["code"], "TRACE_ALREADY_PROCESSED")
        self.assertEqual(repeat.headers["x-original-request-id"], first.headers["x-request-id"])
        self.headers["X-GW-User"] = "bob"
        self.assertEqual((await self.post()).json()["error"]["code"], "TRACE_PAYLOAD_MISMATCH")
        self.headers["X-GW-User"] = "alice"
        self.body["messages"][0]["content"] = "other"
        self.assertEqual((await self.post()).json()["error"]["code"], "TRACE_PAYLOAD_MISMATCH")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(len(await self.admin_get("usage")), 1)
        self.assertNotIn(b"private", await asyncio.to_thread(Path(self.db).read_bytes))
        request_id = first.headers["x-request-id"]
        self.assertEqual(len(await self.admin_get(f"usage?trace_id=visit-1&request_id={request_id}")), 1)
        self.assertEqual(await self.admin_get("usage?trace_id=other"), [])

    async def test_concurrent_first_claim(self):
        self.headers["X-GW-Trace-Id"] = "concurrent"
        with redirect_stdout(io.StringIO()):
            results = await asyncio.gather(
                *[
                    self.client.post("/v1/chat/completions", headers=self.headers, json=self.body)
                    for _ in range(6)
                ]
            )
        self.assertEqual(sorted(r.status_code for r in results), [200, 409, 409, 409, 409, 409])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(len(await self.admin_get("usage")), 1)

    async def test_scope_by_key_and_no_claim_on_bad_request(self):
        self.headers["X-GW-Trace-Id"] = "visit-2"
        self.headers["X-GW-System"] = "unknown"
        self.assertEqual((await self.post()).status_code, 403)
        self.headers["X-GW-System"] = "crm"
        self.assertEqual((await self.post()).status_code, 200)
        key = await self.client.post("/admin/keys", headers=self.admin, json={"expires_at": None})
        self.headers["Authorization"] = "Bearer " + key.json()["key"]
        self.assertEqual((await self.post()).status_code, 200)
        self.assertEqual(len(self.calls), 2)

    async def test_concurrent_stream_and_interrupted_retry(self):
        first_frame = asyncio.Event()
        release = asyncio.Event()

        class Slow(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield FIRST.encode()
                first_frame.set()
                await release.wait()

        self.headers["X-GW-Trace-Id"] = "visit-3"
        self.body["stream"] = True
        self.reply = httpx.Response(200, stream=Slow(), headers={"content-type": "text/event-stream"})
        with redirect_stdout(io.StringIO()), self.subTest("overlapping requests"):
            async with asyncio.timeout(5):
                first = asyncio.create_task(
                    self.client.post("/v1/chat/completions", headers=self.headers, json=self.body)
                )
                await first_frame.wait()
                try:
                    repeat = await self.post()
                    self.assertEqual(repeat.json()["error"]["code"], "TRACE_IN_PROGRESS")
                finally:
                    release.set()
                    await first
        self.assertEqual((await self.post()).json()["error"]["code"], "TRACE_ALREADY_PROCESSED")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(len(await self.admin_get("usage")), 1)

    async def test_timeout_remains_claimed_but_open_circuit_does_not(self):
        self.reply = httpx.ReadTimeout("timed out")
        with patch("gateway.channels.monotonic", return_value=100) as clock:
            for i in range(5):
                self.headers["X-GW-Trace-Id"] = str(i)
                self.assertEqual((await self.post()).status_code, 504)
            self.assertEqual((await self.post()).status_code, 409)
            self.headers["X-GW-Trace-Id"] = "no-attempt"
            self.assertEqual((await self.post()).status_code, 503)
            clock.return_value = 131
            self.reply = {"choices": [{"message": {"content": "ok"}}]}
            self.assertEqual((await self.post()).status_code, 200)
