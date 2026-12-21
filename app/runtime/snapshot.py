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
        self._staff_by_id: dict[str, dict[str, Any]] = {}
        self._price_policies: dict[str, dict[str, Any]] = {}  # policy_id -> row（仅已发布）
        self._price_versions: dict[str, dict[str, Any]] = {}  # version_id -> row
        self._settings: dict[str, Any] = {}
        # 调用面高频开关：从 sys_settings 预解析为类型化字段，热路径零字典查找/零类型转换。
        self.user_employee_no_required: bool = False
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
        self._staff_by_id = {row["id"]: dict(row) for row in rows.get("staff", [])}
        self._price_policies = {row["id"]: dict(row) for row in rows.get("price_policies", [])}
        self._price_versions = {row["id"]: dict(row) for row in rows.get("price_policy_versions", [])}
        self._settings = {row["setting_key"]: row["setting_value"] for row in rows.get("sys_settings", [])}
        # 预解析高频开关（布尔值可能是 JSONB bool 或字符串，统一按真值判定）
        self.user_employee_no_required = self._as_bool(
            self._settings.get("gateway.user_employee_no_format_required", False)
        )
        self.loaded.set()

    @staticmethod
    def _as_bool(value: Any) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.strip().lower() in ("true", "1", "yes")
        return bool(value)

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

    def staff(self, staff_id: str | None) -> dict[str, Any] | None:
        if not staff_id:
            return None
        return self._staff_by_id.get(staff_id)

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
        """按查找键匹配限额规则（§5.6 + 原型「各层独立，取最严；默认兜底」）。

        语义：
        - 同 (metric, window) 组合下所有命中的非默认层规则**全部生效**——任一超限即拒
          （等价于取最严），且用量向全部命中计数器累加（保证单层规则增删后其余层用量连续）；
        - GLOBAL_DEFAULT 仅在该组合无任何非默认规则命中时兜底（原型：没有任何规则命中时生效）。
        """
        key_rank = {target_key: index for index, (_, target_key) in enumerate(lookup_keys)}
        matched: list[dict[str, Any]] = []
        layered_combos: set[tuple[str, str]] = set()
        defaults: dict[tuple[str, str], dict[str, Any]] = {}
        for rule in self._rules:
            rank = key_rank.get(rule["target_key"])
            if rank is None:
                continue
            combo = (rule["metric"], rule["window_unit"])
            if rule["layer"] == "GLOBAL_DEFAULT":
                defaults[combo] = rule  # 唯一索引保证同组合至多一条
                continue
            layered_combos.add(combo)
            matched.append(rule)
        for combo, rule in defaults.items():
            if combo not in layered_combos:
                matched.append(rule)
        return matched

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

    def pricing_for_alias(self, alias_row: dict[str, Any]) -> dict[str, Any] | None:
        """别名当前的计价上下文：生效版本 periods。未绑策略 / 策略未发布 / 无版本返回 None。

        返回 {price_version_id, periods}；准入时捕获，响应后按此时冻结口径计价。
        """
        policy_id = alias_row.get("price_policy_id")
        if not policy_id:
            return None
        policy = self._price_policies.get(policy_id)
        if not policy or not policy.get("current_version_id"):
            return None
        version = self._price_versions.get(policy["current_version_id"])
        if not version:
            return None
        return {"price_version_id": version["id"], "periods": version["periods"]}

    def published_aliases(self) -> list[str]:
        return sorted(name for name, row in self._aliases.items() if row["status"] == "PUBLISHED")

    def stats(self) -> dict[str, int | bool]:
        """监控端点用的快照规模计数（不暴露行内容）。"""
        return {
            "loaded": self.loaded.is_set(),
            "channels": len(self._channels),
            "channel_models": len(self._channel_models),
            "aliases": len(self._aliases),
            "rules": len(self._rules),
            "kills": len(self._kills),
            "systems": len(self._systems),
            "keys": len(self._keys_by_hash),
            "price_policies": len(self._price_policies),
            "settings": len(self._settings),
        }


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
