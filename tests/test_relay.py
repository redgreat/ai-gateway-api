import asyncio
import io
import json
from contextlib import redirect_stdout
from unittest.mock import patch

import httpx

from gateway.channels import Circuit

from .support import DONE, FAILOVER_OPTIONS, FIRST, USAGE, GatewayCase, sse


class ForwardTest(GatewayCase):
    options = FAILOVER_OPTIONS

    async def test_stream(self):
        self.body["stream"] = True
        self.body["stream_options"] = {"include_usage": True}
        self.reply = sse(FIRST + USAGE + DONE)
        response = await self.post()
        self.assertEqual(response.status_code, 200)
        self.assertIn("crm-summary", response.text)
        self.assertIn("completion_tokens", response.text)
        self.assertNotIn("deployment", response.text)
        self.assertTrue(response.text.endswith(DONE))
        self.assertTrue(json.loads(self.calls[0].content)["stream_options"]["include_usage"])
        self.assertEqual(self.event["metering"], "reported")
        self.assertEqual(self.event["cost_cny"], "0.00000975")
        (row,) = await self.admin_get("usage")
        self.assertEqual(row["completion_tokens"], 2)
        self.assertEqual(row["attempts"][0]["outcome"], "completed")

    async def test_first_frame_and_disconnect(self):
        delivered = asyncio.Event()
        closed = asyncio.Event()

        class Upstream(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield FIRST[:25].encode()
                yield FIRST[25:].encode()
                await delivered.wait()
                await asyncio.Event().wait()

            async def aclose(self):
                closed.set()

        self.reply = httpx.Response(200, stream=Upstream(), headers={"content-type": "text/event-stream"})
        scope = {
            "type": "http",
            "method": "POST",
            "path": "/v1/chat/completions",
            "query_string": b"",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "headers": [(b"authorization", b"Bearer internal-key"), (b"content-type", b"application/json")],
        }
        messages = [{"type": "http.request", "body": json.dumps(self.body | {"stream": True}).encode()}]

        async def receive():
            if messages:
                return messages.pop()
            await delivered.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            if b"private" in message.get("body", b""):
                delivered.set()

        with redirect_stdout(io.StringIO()):
            async with asyncio.timeout(3):
                await self.app(scope, receive, send)
        self.assertTrue(delivered.is_set())
        self.assertTrue(closed.is_set())
        (row,) = await self.admin_get("usage")
        self.assertEqual(row["attempts"][0]["outcome"], "client_disconnected")
        self.assertEqual(row["cost_status"], "pending")
        self.assertEqual(len(self.calls), 1)

    async def test_usage_only_frame_hidden_by_default(self):
        self.body["stream"] = True
        self.reply = sse(FIRST + USAGE + DONE)
        result = await self.post()
        self.assertNotIn("completion_tokens", result.text)
        self.assertEqual(self.event["completion_tokens"], 2)

    async def test_partial_count(self):
        self.reply["usage"] = {"completion_tokens": 2, "prompt_tokens": -1}
        await self.post()
        self.assertEqual(self.event["cost_status"], "pending")
        self.assertEqual(self.event["cost_cny"], "0.000006")

    async def test_stream_failover_before_first(self):
        self.body["stream"] = True
        self.queue = [sse("data: broken\n\n"), sse(FIRST + USAGE + DONE)]
        self.assertTrue((await self.post()).text.endswith(DONE))
        self.assertEqual(self.event["channel"], "secondary")
        self.assertEqual(self.event["cost_cny"], "0.000014")
        self.assertEqual([a["outcome"] for a in self.event["attempts"]], ["failed", "completed"])

    async def test_failover_chain_requires_republish_after_config_change(self):
        await self.start_gateway(SECONDARY_URL="https://changed.invalid/chat")
        self.assertEqual((await self.post()).status_code, 503)
        published = await self.client.post("/admin/routes/primary", headers=self.admin)
        self.assertEqual(published.json()["version"], 2)
        self.assertEqual((await self.post()).status_code, 200)

    async def test_stream_interrupted(self):
        self.body["stream"] = True
        for suffix in ("", USAGE):
            self.reply = sse(FIRST + suffix)
            result = await self.post()
            self.assertNotIn("[DONE]", result.text)
            self.assertIn("UPSTREAM_INTERRUPTED", result.text)
            self.assertEqual(self.event["metering"], "pending")
            self.assertEqual(self.event["cost_status"], "pending")
            self.assertEqual(len(self.event["attempts"]), 1)
        (group,) = await self.admin_get("costs")
        self.assertEqual(group["pending"], 2)
        self.assertEqual(group["pending_known_cny"], "0.00000975")
        self.assertEqual(group["estimated_cny"], "0")
        self.assertEqual(len(self.calls), 2)

    async def test_costs_and_nonretryable_errors(self):
        self.reply["usage"] = {
            "prompt_tokens": 3,
            "completion_tokens": 2,
            "prompt_tokens_details": {"cached_tokens": 1},
            "completion_tokens_details": {"reasoning_tokens": 2},
        }
        await self.post()
        self.queue = [httpx.ReadTimeout("timeout")]
        await self.post()
        self.assertEqual(self.event["channel"], "secondary")
        self.queue = [httpx.Response(400, text="private")]
        result = await self.post()
        self.assertEqual(result.status_code, 502)
        self.assertNotIn("private", result.text)
        self.assertEqual(len(self.calls), 4)
        self.headers["X-GW-Module"] = "other"
        await self.post()
        (group,) = await self.admin_get("costs?user=alice&module=visit_summary")
        self.assertEqual(group["calls"], 3)
        self.assertEqual(group["not_charged"], 1)
        self.assertEqual(group["estimated_cny"], "0.00002375")
        self.assertEqual(len(await self.admin_get("costs")), 2)

    async def test_circuit(self):
        with patch("gateway.channels.monotonic", return_value=100) as clock:
            for _ in range(5):
                self.queue = [httpx.Response(503)]
                self.assertEqual((await self.post()).status_code, 200)
                self.assertEqual(self.event["channel"], "secondary")
            health = (await self.admin_get("routes"))["health"]["primary"]
            self.assertEqual(health["retry_in_seconds"], 30)
            clock.return_value = 129
            await self.post()
            self.assertEqual(self.event["channel"], "secondary")
            self.assertEqual(len(self.event["attempts"]), 1)
            clock.return_value = 130
            await self.post()
            self.assertEqual(self.event["channel"], "primary")
            self.assertEqual((await self.admin_get("routes"))["health"]["primary"]["failures"], 0)

    def test_single_probe(self):
        with patch("gateway.channels.monotonic", return_value=100) as clock:
            circuit = Circuit()
            stale = circuit.acquire()
            for _ in range(5):
                circuit.finish(circuit.acquire(), False)
            circuit.finish(stale, True)
            self.assertIsNone(circuit.acquire())
            clock.return_value = 131
            probe = circuit.acquire()
            self.assertIsNone(circuit.acquire())
            circuit.finish(probe, False)
            self.assertIsNone(circuit.acquire())
