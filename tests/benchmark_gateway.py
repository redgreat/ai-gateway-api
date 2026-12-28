"""AIGW_BENCH_REDIS_SERVER 指向 redis-server，显式执行 pytest -s tests/benchmark_gateway.py。"""

import asyncio
import json
import math
import os
import secrets
import socket
import subprocess
import time
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import redis
import redis.asyncio as aioredis
from conftest import CHAT_PAYLOAD, CHAT_RESPONSE, invoke_headers
from test_upstream_isolation import context, make_pipeline, upstream

from app.gateway.ratelimit import TOKEN_SUM_LUA, compile_rule
from app.services import routing_service


@pytest.fixture
def fake_redis(tmp_path, monkeypatch):
    """替换模拟实例，仅启动独立的临时 Redis。"""
    if not os.getenv("AIGW_BENCH_REDIS_SERVER"):
        pytest.skip("本地压测需要显式指定 AIGW_BENCH_REDIS_SERVER")
    executable = Path(os.environ["AIGW_BENCH_REDIS_SERVER"]).resolve(strict=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    password = secrets.token_hex(24)
    config = tmp_path / "bench.conf"
    config.write_text(f'bind 127.0.0.1\nport {port}\nrequirepass {password}\nsave ""\nappendonly no\n')
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with subprocess.Popen([str(executable), config.name], cwd=tmp_path, creationflags=flags) as proc:  # noqa: S603 - 只使用开发者指定的测试程序，不经过 shell
        try:
            with redis.Redis(host="127.0.0.1", port=port, password=password, socket_timeout=1) as probe:
                for _ in range(80):
                    if proc.poll() is not None:
                        pytest.fail("临时 Redis 启动失败")
                    try:
                        if probe.ping():
                            break
                    except redis.ConnectionError:
                        time.sleep(0.05)
                else:
                    pytest.fail("临时 Redis 启动超时")

            def connect(_url, **kwargs):
                return aioredis.Redis(host="127.0.0.1", port=port, password=password, **kwargs)

            monkeypatch.setattr(aioredis, "from_url", connect)
            yield
        finally:
            if proc.poll() is None:
                proc.terminate()
            config.unlink(missing_ok=True)


def report(label, **values):
    print("BENCH", label, json.dumps(values))


async def load(client, headers, n, concurrency, *, stream=False):
    samples = []
    work = iter(range(n))
    payload = {**CHAT_PAYLOAD, "stream": stream}

    async def worker():
        for _ in work:
            start = time.perf_counter()
            resp = await client.post("/v1/chat/completions", json=payload, headers=headers)
            samples.append((time.perf_counter() - start) * 1000)
            assert resp.status_code == 200, resp.text[:250]
            if stream:
                assert resp.text.rstrip().endswith("data: [DONE]") and '"usage"' in resp.text
            else:
                assert resp.json()["usage"]["total_tokens"] == 15

    start = time.perf_counter()
    await asyncio.gather(*(worker() for _ in range(concurrency)))
    elapsed = time.perf_counter() - start
    assert len(samples) == n
    samples.sort()
    return {
        "n": n,
        "concurrency": concurrency,
        "rps": round(n / elapsed, 1),
        **{f"p{q}_ms": round(samples[math.ceil(n * q / 100) - 1], 2) for q in (50, 95, 99)},
    }


async def wait_for_delivery(state, expected):
    async with asyncio.timeout(60):
        # 跨进程 Redis 暂存回执没有本地事件。
        while state.sink.written < expected or await state.redis.zcard(state.sink.key):  # noqa: ASYNC110
            await asyncio.sleep(0.05)
        while True:
            async with state.pool.connection() as conn:
                cur = await conn.execute("SELECT count(*) AS n FROM usage_retries")
                if not (await cur.fetchone())["n"]:
                    break
            await asyncio.sleep(0.05)
    assert state.sink.dropped == 0


async def compare_large_window(state, client, headers, rule, total):
    """只切换 Token 预检算法，其余请求、结算和日志路径保持一致。"""
    limiter = state.pipeline.limiter
    compiled = compile_rule(rule, prefix=limiter.prefix)
    key = compiled.redis_key
    read = limiter.read_usage
    # 用固定的历史时间戳隔离人工样本，不覆盖真实压测请求生成的计数。
    score = int(time.time() * 1000) - 600_000
    seed = {f"15:{i:032x}": score for i in range(50_000)}
    assert await state.redis.zadd(key, seed) == len(seed)

    async def scan(raw):
        if raw["metric"] != rule["metric"]:
            return await read(raw)
        return float(await state.redis.eval(TOKEN_SUM_LUA, 1, key, int(time.time() * 1000), compiled.window_ms))

    try:
        assert await read(rule) == (total + len(seed)) * 15
        for mode, reader in (("full", scan), ("incremental", read)):
            with patch.object(limiter, "read_usage", reader):
                stats = await load(client, headers, 200, 8)
            total += stats["n"]
            await wait_for_delivery(state, total)
            assert await read(rule) == (total + len(seed)) * 15
            report("large_window_invoke", mode=mode, **stats)
    finally:
        await state.redis.zremrangebyscore(key, score, score)
    assert await read(rule) == total * 15
    return total


async def measure_isolation(server, limit):
    """真实 HTTP 连接池，四个慢请求先到，随后三个正常请求竞争连接。"""
    samples = []
    rejected = 0
    async with (
        upstream(slow=True) as (slow, entered, release),
        upstream() as (fast, _, _),
        httpx.AsyncClient(limits=httpx.Limits(max_connections=4), trust_env=False) as client,
    ):
        fast.timeout_pool = 0.5
        pipeline = make_pipeline(client, server, limit)

        async def probe():
            start = time.perf_counter()
            status, _ = await pipeline.invoke_non_stream(context(), [fast], {})
            assert status == 200
            samples.append((time.perf_counter() - start) * 1000)

        waves = 50
        for _ in range(waves):
            release.clear()
            busy = [asyncio.create_task(pipeline.invoke_non_stream(context(), [slow], {})) for _ in range(4)]
            try:
                async with asyncio.timeout(3):
                    for _ in range(limit):
                        await entered.get()
                timer = asyncio.get_running_loop().call_later(0.08, release.set)
                try:
                    await asyncio.gather(*(probe() for _ in range(3)))
                    await release.wait()
                finally:
                    timer.cancel()
            finally:
                release.set()
                results = await asyncio.gather(*busy)
            assert sum(status == 200 for status, _ in results) == limit
            rejected += sum(status == 503 for status, _ in results)
    assert rejected == waves * (4 - limit)
    samples.sort()
    report(
        "isolation",
        channel_limit=limit,
        slow_requests=waves * 4,
        slow_rejected=rejected,
        fast_ok=len(samples),
        fast_p50_ms=round(samples[len(samples) // 2 - 1], 2),
        fast_p99_ms=round(samples[math.ceil(len(samples) * 0.99) - 1], 2),
    )


async def measure(app, headers, rules):
    state = app.state.aigw
    assert await state.reloader.load_once()
    server = state.redis
    info = await server.info("server")
    report("redis", version=info["redis_version"])

    sse = (
        'data: {"choices":[{"delta":{"content":"hello"}}]}\n\n'
        + "data: "
        + json.dumps({"choices": [], "usage": CHAT_RESPONSE["usage"]})
        + "\n\ndata: [DONE]\n\n"
    ).encode()

    async def upstream(request):
        if json.loads(request.content).get("stream"):
            return httpx.Response(200, content=sse, headers={"Content-Type": "text/event-stream"})
        return httpx.Response(200, json=CHAT_RESPONSE)

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as mock,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://bench.local") as client,
    ):
        with patch.object(state.pipeline, "http_client", mock):
            total = 40
            await load(client, headers, total, 8)
            await wait_for_delivery(state, total)
            initial = (await server.info("memory"))["used_memory"]
            for concurrency in (1, 8, 32):
                stats = await load(client, headers, 400, concurrency)
                total += stats["n"]
                await wait_for_delivery(state, total)
                report("invoke", **stats, memory_delta=(await server.info("memory"))["used_memory"] - initial)

            stats = await load(client, headers, 200, 8, stream=True)
            total += stats["n"]
            await wait_for_delivery(state, total)
            report("stream", **stats)
            total = await compare_large_window(state, client, headers, rules[0], total)
            with patch.object(state.sink, "_commit", AsyncMock(side_effect=ConnectionError())):
                await load(client, headers, 50, 8)
                total += 50
                async with asyncio.timeout(8):
                    while state.sink.pending:  # noqa: ASYNC110 - 等待故障批次出队
                        await asyncio.sleep(0.02)
                assert await server.zcard(state.sink.key) == 50
                size = await server.memory_usage(state.sink.key, samples=0)
            start = time.perf_counter()
            await wait_for_delivery(state, total)
            report("log_recovery", n=50, seconds=round(time.perf_counter() - start, 2), staged_bytes=size)

            with patch.object(state.pipeline.limiter, "record_post_usage", AsyncMock(side_effect=ConnectionError())):
                await load(client, headers, 20, 8)
                total += 20
            start = time.perf_counter()
            await wait_for_delivery(state, total)
            report("usage_recovery", n=20, seconds=round(time.perf_counter() - start, 2))

    async with state.pool.connection() as conn:
        cur = await conn.execute("""SELECT count(*) AS logs, count(DISTINCT ext->>'settlement_id') AS events,
            sum(total_tokens) AS tokens, sum(total_cost) AS cost,
            count(*) FILTER (WHERE is_stream) AS streams,
            count(*) FILTER (WHERE status='SUCCESS' AND total_tokens=15 AND cost_status='PRICED') AS valid
            FROM model_call_logs""")
        check = await cur.fetchone()
    assert check["events"] == check["logs"] == check["valid"] == total
    assert check["streams"] == 200
    assert check["tokens"] == total * 15
    limiter = state.pipeline.limiter
    for rule in rules:
        expected = float(check["cost"]) if rule["metric"] == "COST" else total * 15
        actual = await limiter.read_usage(rule)
        assert actual == pytest.approx(expected)
    report("verified", logs=total, tokens=int(check["tokens"]), cost=float(check["cost"]), dropped=state.sink.dropped)

    rule = {**rules[0], "target_key": "SYSTEM:window"}
    compiled = compile_rule(rule, prefix=limiter.prefix)
    key = compiled.redis_key
    for n in (100, 1000, 10000, 50000):
        await server.delete(key, f"{{{key}}}:tokens")
        now = int(time.time() * 1000)
        await server.zadd(key, {f"15:{i:032x}": now for i in range(n)})
        # 同一批数据交替测量全量求和与增量读取，单列冷启动重建耗时。
        start = time.perf_counter()
        assert await limiter.read_usage(rule) == n * 15
        cold = (time.perf_counter() - start) * 1000
        times, scans = [], []
        for _ in range(100):
            start = time.perf_counter()
            value = await server.eval(TOKEN_SUM_LUA, 1, key, int(time.time() * 1000), compiled.window_ms)
            scans.append((time.perf_counter() - start) * 1000)
            assert int(value) == n * 15
            start = time.perf_counter()
            assert await limiter.read_usage(rule) == n * 15
            times.append((time.perf_counter() - start) * 1000)
        report(
            "window",
            n=n,
            bytes=await server.memory_usage(key, samples=0),
            cache_bytes=await server.memory_usage(f"{{{key}}}:tokens") or 0,
            first_ms=round(cold, 3),
            scan_p99_ms=round(sorted(scans)[98], 3),
            p50_ms=round(sorted(times)[49], 3),
            p99_ms=round(sorted(times)[98], 3),
        )

    # 真实 Redis 复核旧成员与新写入混用、重放和窗口过期。
    for _ in range(2):
        await limiter.record_post_usage([rule], tokens=7, event_id="once")
    assert await limiter.read_usage(rule) == n * 15 + 7
    assert await limiter._token_window(compiled, now + compiled.window_ms) == 7


async def test_isolation_benchmark(fake_redis):
    # 独立于 gateway_env，避免 UCS 的 respx 拦截本地 HTTP 请求。
    async with aioredis.from_url("redis://127.0.0.1", decode_responses=True) as server:
        for limit in (4, 3):
            await measure_isolation(server, limit)


async def test_benchmark(gateway_env):
    rules = []
    async with gateway_env["pool"].connection() as conn:
        for metric, window in (("TOKENS", "HOUR"), ("COST", "DAY")):
            rule = await routing_service.create_rule(
                conn,
                values={
                    "layer": "SYSTEM",
                    "target": {"system_code": "crm"},
                    "metric": metric,
                    "window_unit": window,
                    "threshold": 1000000,
                    "action": "REJECT",
                },
                operator_id=gateway_env["operator"],
            )
            rules.append(rule)
        await conn.commit()
    client = gateway_env["client"]
    client.portal.call(measure, client.app, invoke_headers(gateway_env["key"]["plaintext"]), rules)
