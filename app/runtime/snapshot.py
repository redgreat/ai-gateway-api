"""配置快照：调用面只读内存，不逐请求查库。

装载：启动全量 + LISTEN/NOTIFY 即时重载 + 兜底周期轮询。
密钥在内存中解密存放（进程内存即信任边界）；不出现在任何日志 / 接口。
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
from datetime import UTC, datetime
from typing import Any

import psycopg
from psycopg_pool import AsyncConnectionPool

from app.crypto import decrypt_secret
from app.repositories import snapshot_repo

logger = logging.getLogger("aigw.snapshot")


def _json_value(value: Any) -> str:
    if isinstance(value, bytes | bytearray | memoryview):
        return bytes(value).hex()
    if isinstance(value, datetime) and value.tzinfo is not None:
        return value.astimezone(UTC).isoformat()
    return str(value)


def config_version(rows: dict[str, list[dict[str, Any]]], master_key: bytes) -> str:
    """比较同部署的配置内容，忽略查询返回顺序，保留候选和计价时段等数组的顺序。"""
    digest = hmac.new(master_key, b"aigw.snapshot.v1", "sha256")
    for table, records in sorted(rows.items()):
        digest.update(table.encode())
        encoded = sorted(json.dumps(row, sort_keys=True, default=_json_value, separators=(",", ":")) for row in records)
        for item in encoded:
            digest.update(item.encode())
    return digest.hexdigest()[:24]


class SnapshotView:
    """单次装载构建的只读视图。发布后不再修改，调用方只保留引用。"""

    def __init__(self, rows: dict[str, list[dict[str, Any]]], *, master_key: bytes, generation: int) -> None:
        self.generation = generation
        self.version = config_version(rows, master_key)
        channels: dict[str, dict[str, Any]] = {}
        for row in rows.get("channels", []):
            item = dict(row)
            blob = item.pop("secret_ciphertext", None)
            if blob and item["admin_status"] == "ACTIVE":
                try:
                    item["_secret"] = decrypt_secret(bytes(blob), master_key, key_version=item["secret_key_version"])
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

    def personal_login(self, key_prefix: str) -> str | None:
        for row in self._keys_by_hash.values():
            if row["key_prefix"] == key_prefix and row["owner_type"] == "PERSONAL":
                staff = self.staff(row.get("bound_staff_id"))
                return staff["zr_employee_no"].lower() if staff else None
        return None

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
        # 多层同时超限时，各进程按同一层级和指标顺序解释首个命中。
        return sorted(matched, key=lambda r: (key_rank[r["target_key"]], r["metric"], r["window_unit"]))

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

    def stats(self) -> dict[str, int | bool | str]:
        """监控端点用的快照规模计数（不暴露行内容）。"""
        return {
            "loaded": self.generation > 0,
            "config_version": self.version,
            "generation": self.generation,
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


class SnapshotStore:
    """先完整构建，再一次性发布。构建失败时保留上一次可用视图。"""

    def __init__(self, *, master_key: bytes) -> None:
        self._master_key = master_key
        self._current = SnapshotView({}, master_key=master_key, generation=0)
        self.loaded = asyncio.Event()
        self.changed = asyncio.Event()

    @property
    def current(self) -> SnapshotView:
        return self._current

    def apply_rows(self, rows: dict[str, list[dict[str, Any]]]) -> None:
        self._current = SnapshotView(rows, master_key=self._master_key, generation=self._current.generation + 1)
        self.loaded.set()
        self.changed.set()

    @property
    def user_employee_no_required(self) -> bool:
        return self.current.user_employee_no_required

    def key_by_hash(self, key_hash: str) -> dict[str, Any] | None:
        return self.current.key_by_hash(key_hash)

    def staff(self, staff_id: str | None) -> dict[str, Any] | None:
        return self.current.staff(staff_id)

    def setting(self, key: str, default: Any = None) -> Any:
        return self.current.setting(key, default)

    def stats(self) -> dict[str, int | bool | str]:
        return self.current.stats()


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
        self._tasks: list[asyncio.Task[None]] = []
        self._stopped = asyncio.Event()
        self._load_lock = asyncio.Lock()

    async def load_once(self) -> bool:
        # NOTIFY 和轮询共用一把写锁，防止慢查询晚发布覆盖更新的配置。
        async with self._load_lock:
            try:
                async with self.pool.connection() as conn, conn.transaction():
                    await conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                    rows = await snapshot_repo.load_snapshot_rows(conn)
                self.store.apply_rows(rows)
                return True
            except (psycopg.Error, OSError, KeyError, ValueError, TypeError) as exc:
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
                # 首载到 LISTEN 生效之间以及断线期间的通知不会重放，订阅后补读一次。
                await self.load_once()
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
        if not await self.load_once():
            raise RuntimeError("首次加载运行时配置失败")
        self._tasks = [
            asyncio.create_task(self._listen_loop(), name="snapshot-listen"),
            asyncio.create_task(self._poll_loop(), name="snapshot-poll"),
        ]

    async def stop(self) -> None:
        self._stopped.set()
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
