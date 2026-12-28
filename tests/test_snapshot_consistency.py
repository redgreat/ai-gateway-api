"""热更新期间的请求一致性、快照发布和装载事务。"""

import asyncio
import time
from unittest.mock import AsyncMock, Mock

import fakeredis.aioredis
import pytest
from conftest import TEST_PEPPER, invoke_headers
from lunz.core.timeutil import utcnow

from app.crypto import encrypt_secret, hash_api_key
from app.domain.enums import Endpoint
from app.gateway.pipeline import GatewayPipeline
from app.repositories import snapshot_repo
from app.runtime.snapshot import SnapshotReloader, SnapshotStore
from app.runtime.snapshot_peers import SnapshotPeers

MASTER = bytes(32)
KEY = "snapshot-test-key-000001"


def config(version: int) -> dict:
    candidate = {"channel_model_id": "model", "channel_id": "ch", "upstream_model": f"model-{version}"}
    return {
        "channels": [
            {
                "id": "ch",
                "admin_status": "ACTIVE",
                "protocol": "OPENAI_COMPATIBLE",
                "base_url": f"https://v{version}.test",
                "secret_key_version": 1,
                "secret_ciphertext": encrypt_secret(f"secret-{version}", MASTER),
            }
        ],
        "channel_models": [
            {"id": "model", "channel_id": "ch", "is_enabled": True, "upstream_model": candidate["upstream_model"]}
        ],
        "model_aliases": [{"alias": "demo", "status": "PUBLISHED", "current_revision_id": "r", "price_policy_id": "p"}],
        "model_alias_revisions": [{"id": "r", "revision_no": version, "candidates": [candidate]}],
        "api_keys": [
            {
                "id": "key",
                "key_prefix": "prefix",
                "key_hash": hash_api_key(KEY, TEST_PEPPER),
                "key_type": "MODEL",
                "owner_type": "SYSTEM",
                "status": "ACTIVE",
            }
        ],
        "integrated_systems": [{"system_code": "crm", "status": "ACTIVE"}],
        "price_policies": [{"id": "p", "current_version_id": str(version)}],
        "price_policy_versions": [{"id": str(version), "periods": []}],
        "sys_settings": [{"setting_key": "invoke.attachment_max_mb", "setting_value": version}],
        "routing_rules": [
            {
                "layer": "SYSTEM",
                "target_key": "SYSTEM:crm",
                "metric": "RPM",
                "window_unit": "MINUTE",
                "threshold": version,
                "is_enabled": True,
                "action": "REJECT",
            }
        ],
    }


async def test_request_pins_config_across_admission_and_breaker_await() -> None:
    store = SnapshotStore(master_key=MASTER)
    store.apply_rows(config(1))
    breaker = AsyncMock()
    limiter = AsyncMock()
    limiter.check_and_consume.return_value = (True, None)
    limiter.redis = AsyncMock()
    pipeline = GatewayPipeline(
        snapshot=store, limiter=limiter, breaker=breaker, sink=Mock(), http_client=Mock(), pepper=TEST_PEPPER
    )
    payload = {"model": "demo"}

    def resolve():
        return pipeline.policies.resolve_context(
            request_id="test",
            headers={k.lower(): v for k, v in invoke_headers(KEY).items()},
            payload=payload,
            endpoint=Endpoint.CHAT_COMPLETIONS,
            client_ip=None,
            started=time.perf_counter(),
            request_start_wall=utcnow(),
        )

    ctx, alias = resolve()
    store.apply_rows(config(2))
    await pipeline.policies.admit(ctx, alias, payload)
    assert ctx.pricing["price_version_id"] == "1"
    assert ctx.limit_rules[0]["threshold"] == 1
    assert ctx.snapshot.setting("invoke.attachment_max_mb") == 1

    async def available_targets(keys: list[str]) -> set[str]:
        if "ch:ch" in keys and store.current.generation == 2:
            store.apply_rows(config(3))
        return set(keys)

    breaker.available_targets.side_effect = available_targets
    [old] = await pipeline.select_targets(ctx, alias)
    assert (old.base_url, old.secret, old.upstream_model) == ("https://v1.test", "secret-1", "model-1")
    assert ctx.decision_trace[0]["generation"] == ctx.alias_revision_no == 1

    newer, new_alias = resolve()
    await pipeline.policies.admit(newer, new_alias, payload)
    [new] = await pipeline.select_targets(newer, new_alias)
    assert (new.base_url, new.secret, new.upstream_model) == ("https://v3.test", "secret-3", "model-3")
    assert newer.pricing["price_version_id"] == "3"
    assert newer.limit_rules[0]["threshold"] == 3
    assert newer.decision_trace[0]["generation"] == newer.alias_revision_no == 3


def test_failed_build_preserves_entire_previous_view() -> None:
    store = SnapshotStore(master_key=MASTER)
    store.apply_rows(config(1))
    previous = store.current
    malformed = config(2)
    malformed["sys_settings"] = [{}]
    with pytest.raises(KeyError):
        store.apply_rows(malformed)
    assert store.current is previous
    assert store.current.channel("ch")["base_url"] == "https://v1.test"
    assert store.current.setting("invoke.attachment_max_mb") == 1


@pytest.mark.realpg
async def test_reload_serializes_writers_and_reads_one_database_version(db_pool, monkeypatch) -> None:
    store = SnapshotStore(master_key=MASTER)
    reloader = SnapshotReloader(db_pool, store)
    first_read = asyncio.Event()
    resume = asyncio.Event()
    observed = []

    async with db_pool.connection() as writer:
        await writer.execute("CREATE TABLE snapshot_marker (version integer)")
        await writer.execute("INSERT INTO snapshot_marker VALUES (1)")
        await writer.commit()

        async def load(conn):
            async def version():
                cur = await conn.execute(
                    "SELECT version, current_setting('transaction_read_only') AS ro FROM snapshot_marker"
                )
                row = await cur.fetchone()
                assert row["ro"] == "on"
                return row["version"]

            before = await version()
            observed.append(before)
            if before == 1:
                first_read.set()
                await resume.wait()
            assert await version() == before
            return config(before)

        monkeypatch.setattr(snapshot_repo, "load_snapshot_rows", load)
        first = asyncio.create_task(reloader.load_once())
        try:
            await asyncio.wait_for(first_read.wait(), timeout=5)
            await writer.execute("UPDATE snapshot_marker SET version = 2")
            await writer.commit()
            second = asyncio.create_task(reloader.load_once())
            await asyncio.sleep(0)
            assert observed == [1]
        finally:
            resume.set()
        assert await asyncio.gather(first, second) == [True, True]
    assert observed == [1, 2]
    assert store.current.channel("ch")["base_url"] == "https://v2.test"


async def test_initial_failure_does_not_serve_empty_configuration(monkeypatch) -> None:
    store = SnapshotStore(master_key=MASTER)
    reloader = SnapshotReloader(Mock(), store)
    monkeypatch.setattr(reloader, "load_once", AsyncMock(return_value=False))
    with pytest.raises(RuntimeError, match="首次加载"):
        await reloader.start()
    assert not store.loaded.is_set()
    assert store.current.generation == 0
    await reloader.stop()


async def test_listener_refreshes_after_subscribing_and_closes_on_shutdown(monkeypatch) -> None:
    store = SnapshotStore(master_key=MASTER)
    reloader = SnapshotReloader(Mock(), store)
    subscribed = asyncio.Event()
    listening = asyncio.Event()
    conn = AsyncMock()

    async def subscribe(sql):
        assert sql == "LISTEN config_changed"
        subscribed.set()

    async def notifications():
        listening.set()
        await asyncio.Event().wait()
        yield None

    async def load():
        store.apply_rows(config(2 if subscribed.is_set() else 1))
        return True

    conn.execute.side_effect = subscribe
    conn.notifies = notifications
    monkeypatch.setattr("app.runtime.snapshot.psycopg.AsyncConnection.connect", AsyncMock(return_value=conn))
    monkeypatch.setattr(reloader, "load_once", load)
    await reloader.start()
    try:
        await asyncio.wait_for(listening.wait(), timeout=2)
        assert store.current.channel("ch")["base_url"] == "https://v2.test"
    finally:
        await reloader.stop()
    conn.close.assert_awaited_once()


def test_shared_version_ignores_query_order_and_tracks_real_changes() -> None:
    first, second = SnapshotStore(master_key=MASTER), SnapshotStore(master_key=MASTER)
    rows = config(1)
    rows["routing_rules"].append({**rows["routing_rules"][0], "layer": "USER", "target_key": "USER:x"})
    first.apply_rows(rows)
    second.apply_rows(config(2))
    rows["routing_rules"].reverse()
    second.apply_rows(dict(reversed(rows.items())))
    assert first.current.generation != second.current.generation
    assert first.current.version == second.current.version
    keys = [("USER", "USER:x"), ("SYSTEM", "SYSTEM:crm")]
    assert first.current.rules_for(keys) == second.current.rules_for(keys)
    rows["routing_rules"][0]["threshold"] += 1
    second.apply_rows(rows)
    assert first.current.version != second.current.version


async def test_heartbeat_reconciles_divergence_and_expires_stale_nodes() -> None:
    first, second = SnapshotStore(master_key=MASTER), SnapshotStore(master_key=MASTER)
    rows = config(1)
    first.apply_rows(rows)
    second.apply_rows(config(2))
    async with fakeredis.aioredis.FakeRedis(decode_responses=True) as redis:
        reloader = AsyncMock()
        a = SnapshotPeers(first, redis, "test:", AsyncMock())
        b = SnapshotPeers(second, redis, "test:", reloader)
        assert await a.report() == {first.current.version: 1}
        assert await b.report() == {first.current.version: 1, second.current.version: 1}
        await redis.hset(a.key, "expired", "1:abcd")
        assert len(await a.report()) == 2
        assert not await redis.hexists(a.key, "expired")

        async def reload():
            second.apply_rows(rows)
            return True

        reloader.load_once.side_effect = reload
        b.start()
        try:
            async with asyncio.timeout(3):
                while await a.report() != {first.current.version: 2}:
                    second.changed.set()
                    await asyncio.sleep(0.01)
            reloader.load_once.assert_awaited_once()
        finally:
            await b.stop()
        assert await a.report() == {first.current.version: 1}
        await a.stop()


async def test_heartbeat_outage_is_unknown() -> None:
    redis = AsyncMock()
    redis.eval.side_effect = ConnectionError()
    peers = SnapshotPeers(SnapshotStore(master_key=MASTER), redis, "test:", AsyncMock())
    assert await peers.report() is None
