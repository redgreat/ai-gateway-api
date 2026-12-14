"""配置快照：调用面只读内存，不逐请求查库。

装载：启动全量 + LISTEN/NOTIFY 即时重载 + 兜底周期轮询。
密钥在内存中解密存放（进程内存即信任边界）；不出现在任何日志 / 接口。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import psycopg
from psycopg_pool import AsyncConnectionPool

from app.crypto import decrypt_secret
from app.repositories import snapshot_repo

logger = logging.getLogger("aigw.snapshot")


class SnapshotStore:
    """内存配置快照。读路径无锁：整体替换引用，读者拿旧版本也无妨。"""

    def __init__(self, *, master_key: bytes) -> None:
        self._master_key = master_key
        self._channels: dict[str, dict[str, Any]] = {}
        self._channel_models: dict[str, dict[str, Any]] = {}
        self._aliases: dict[str, dict[str, Any]] = {}  # alias 名 -> row
        self._revisions: dict[str, dict[str, Any]] = {}
        self._rules: list[dict[str, Any]] = []
        self._kills: dict[str, dict[str, Any]] = {}  # target_key -> row
        self._systems: dict[str, dict[str, Any]] = {}  # system_code -> row
        self._keys_by_hash: dict[str, dict[str, Any]] = {}
        self._settings: dict[str, Any] = {}
        self.loaded = asyncio.Event()
        self.reload_requested = asyncio.Event()

    # ---- 装载 ----

    def apply_rows(self, rows: dict[str, list[dict[str, Any]]]) -> None:
        channels: dict[str, dict[str, Any]] = {}
        for row in rows.get("channels", []):
            item = dict(row)
            blob = item.pop("secret_ciphertext", None)
            if blob and item["admin_status"] == "ACTIVE":
                try:
                    item["_secret"] = decrypt_secret(
                        bytes(blob), self._master_key, key_version=item["secret_key_version"]
                    )
                except Exception:  # noqa: BLE001 - 解密失败说明主密钥不符，渠道不可用但快照照常装载
                    item["_secret"] = None
                    logger.error("snapshot.channel %s 密钥解密失败", item["id"])
            else:
                item["_secret"] = None
            channels[item["id"]] = item

        self._channels = channels
        self._channel_models = {row["id"]: dict(row) for row in rows.get("channel_models", [])}
        self._aliases = {row["alias"]: dict(row) for row in rows.get("model_aliases", [])}
        self._revisions = {row["id"]: dict(row) for row in rows.get("model_alias_revisions", [])}
        self._rules = [dict(row) for row in rows.get("routing_rules", []) if row.get("is_enabled")]
        kills: dict[str, dict[str, Any]] = {}
        for row in rows.get("routing_kills", []):
            kills[row["target_key"]] = dict(row)
        self._kills = kills
        self._systems = {row["system_code"]: dict(row) for row in rows.get("integrated_systems", [])}
        self._keys_by_hash = {row["key_hash"]: dict(row) for row in rows.get("api_keys", [])}
        self._settings = {row["setting_key"]: row["setting_value"] for row in rows.get("sys_settings", [])}
        self.loaded.set()

    # ---- 查询（热路径） ----

    def alias(self, alias: str) -> dict[str, Any] | None:
        row = self._aliases.get(alias)
        if not row or row["status"] != "PUBLISHED" or not row.get("current_revision_id"):
            return None
        revision = self._revisions.get(row["current_revision_id"])
        if not revision:
            return None
        return {**row, "revision": revision}

    def channel(self, channel_id: str) -> dict[str, Any] | None:
        return self._channels.get(channel_id)

    def channel_model(self, model_id: str) -> dict[str, Any] | None:
        return self._channel_models.get(model_id)

    def key_by_hash(self, key_hash: str) -> dict[str, Any] | None:
        return self._keys_by_hash.get(key_hash)

    def system(self, system_code: str) -> dict[str, Any] | None:
        return self._systems.get(system_code)

    def kill_match(self, lookup: dict[str, str]) -> dict[str, Any] | None:
        """lookup: {layer: target_key}；命中任一生效中（未过期）关停返回该行。"""
        from lunz.core.timeutil import utcnow

        for layer, target_key in lookup.items():
            row = self._kills.get(target_key)
            if row is None:
                continue
            expires = row.get("expires_at")
            if expires is not None and expires <= utcnow():
                continue
            return {**row, "hit_layer": layer}
        return None

    def rules_for(self, lookup_keys: list[tuple[str, str]]) -> list[dict[str, Any]]:
        """按查找键顺序匹配限额规则：每个 (metric, window) 组合取最高优先级命中的规则。"""
        key_rank = {target_key: index for index, (_, target_key) in enumerate(lookup_keys)}
        best: dict[tuple[str, str], tuple[int, dict[str, Any]]] = {}
        for rule in self._rules:
            rank = key_rank.get(rule["target_key"])
            if rank is None:
                continue
            combo = (rule["metric"], rule["window_unit"])
            current = best.get(combo)
            if current is None or rank < current[0]:
                best[combo] = (rank, rule)
        return [item[1] for item in best.values()]

    def model_breaker_rule(self, alias: str) -> dict[str, Any] | None:
        """MODEL 层 CIRCUIT_BREAK 规则（熔断触发器）。"""
        target_key = f"MODEL:{alias}"
        for rule in self._rules:
            if rule["target_key"] == target_key and rule["action"] == "CIRCUIT_BREAK":
                return rule
        return None

    def setting(self, key: str, default: Any = None) -> Any:
        """sys_settings 热生效配置读取。"""
        value = self._settings.get(key)
        return default if value is None else value

    def published_aliases(self) -> list[str]:
        return sorted(name for name, row in self._aliases.items() if row["status"] == "PUBLISHED")


class SnapshotReloader:
    """后台任务：全量装载 + NOTIFY 触发即时重载 + 兜底轮询。"""

    def __init__(
        self,
        pool: AsyncConnectionPool,
        store: SnapshotStore,
        *,
        poll_seconds: int = 60,
        notify_channel: str = "config_changed",
    ) -> None:
        self.pool = pool
        self.store = store
        self.poll_seconds = poll_seconds
        self.notify_channel = notify_channel
        self._task: asyncio.Task | None = None
        self._stopped = asyncio.Event()

    async def load_once(self) -> bool:
        try:
            async with self.pool.connection() as conn:
                rows = await snapshot_repo.load_snapshot_rows(conn)
            self.store.apply_rows(rows)
            return True
        except (psycopg.Error, OSError) as exc:
            logger.error("snapshot.reload 失败：%s", type(exc).__name__)
            return False

    async def _listen_loop(self) -> None:
        """LISTEN 通道：任何配置变更通知触发一次全量重载（去抖 200ms）。"""
        while not self._stopped.is_set():
            try:
                conn = await psycopg.AsyncConnection.connect(
                    self.pool.conninfo,
                    autocommit=True,  # type: ignore[attr-defined]
                )
            except (psycopg.Error, OSError):
                await asyncio.sleep(5)
                continue
            try:
                await conn.execute(f"LISTEN {self.notify_channel}")
                async for _ in conn.notifies():
                    if self._stopped.is_set():
                        break
                    await asyncio.sleep(0.2)  # 去抖：同事务多表变更合并成一次重载
                    await self.load_once()
            except (psycopg.Error, OSError):
                await asyncio.sleep(2)
            finally:
                import contextlib

                with contextlib.suppress(Exception):
                    await conn.close()

    async def _poll_loop(self) -> None:
        while not self._stopped.is_set():
            try:
                await asyncio.wait_for(self._stopped.wait(), timeout=self.poll_seconds)
            except TimeoutError:
                await self.load_once()

    async def start(self) -> None:
        await self.load_once()
        self._task = asyncio.create_task(self._listen_loop(), name="snapshot-listen")
        asyncio.create_task(self._poll_loop(), name="snapshot-poll")

    async def stop(self) -> None:
        self._stopped.set()
        if self._task:
            self._task.cancel()
