"""调用面快照装载查询：一次性取出运行所需全部配置。"""

from __future__ import annotations

from typing import Any

from lunz.db.pool import DictConnection


async def load_snapshot_rows(conn: DictConnection) -> dict[str, list[dict[str, Any]]]:
    """加载快照全部数据。密钥密文只在内存快照用，不落地、不出接口。"""
    out: dict[str, list[dict[str, Any]]] = {}

    cur = await conn.execute(
        """SELECT id, name, protocol, base_url, secret_ciphertext, secret_key_version, admin_status,
                  timeout_config, extra_headers
           FROM channels WHERE deleted IS FALSE"""
    )
    out["channels"] = list(await cur.fetchall())

    cur = await conn.execute(
        """SELECT id, channel_id, upstream_model, modality, capabilities, is_enabled
           FROM channel_models WHERE deleted IS FALSE"""
    )
    out["channel_models"] = list(await cur.fetchall())

    cur = await conn.execute(
        """SELECT id, alias, modality, status, current_revision_id, price_policy_id
           FROM model_aliases WHERE deleted IS FALSE"""
    )
    out["model_aliases"] = list(await cur.fetchall())

    cur = await conn.execute("SELECT id, alias_id, revision_no, candidates FROM model_alias_revisions")
    out["model_alias_revisions"] = list(await cur.fetchall())

    cur = await conn.execute(
        """SELECT id, layer, target_key, metric, window_unit, threshold, action, is_enabled
           FROM routing_rules WHERE deleted IS FALSE"""
    )
    out["routing_rules"] = list(await cur.fetchall())

    cur = await conn.execute(
        """SELECT id, layer, target_key, reason, expires_at
           FROM routing_kills WHERE status = 'ACTIVE'"""
    )
    out["routing_kills"] = list(await cur.fetchall())

    cur = await conn.execute(
        """SELECT id, system_code, status, min_sdk_version, required_fields
           FROM integrated_systems WHERE deleted IS FALSE"""
    )
    out["integrated_systems"] = list(await cur.fetchall())

    cur = await conn.execute(
        """SELECT k.id, k.key_prefix, k.key_hash, k.status, k.expires_at, k.rpm_override, k.tpm_override,
                  k.bound_system_id, k.bound_staff_id, k.key_type, k.owner_type, k.allowed_ips,
                  s.zr_employee_no AS bound_employee_no, s.status AS bound_staff_status
           FROM api_keys k
           LEFT JOIN staff s ON s.id = k.bound_staff_id AND s.deleted IS FALSE
           WHERE k.deleted IS FALSE"""
    )
    out["api_keys"] = list(await cur.fetchall())

    cur = await conn.execute(
        """SELECT id, status, current_version_id FROM price_policies
           WHERE deleted IS FALSE AND status = 'PUBLISHED'"""
    )
    out["price_policies"] = list(await cur.fetchall())

    cur = await conn.execute(
        """SELECT v.id, v.policy_id, v.version_no, v.periods
           FROM price_policy_versions v
           JOIN price_policies p ON p.id = v.policy_id
           WHERE p.deleted IS FALSE AND p.status = 'PUBLISHED'"""
    )
    out["price_policy_versions"] = list(await cur.fetchall())

    cur = await conn.execute("SELECT setting_key, setting_value FROM sys_settings WHERE deleted IS FALSE")
    out["sys_settings"] = list(await cur.fetchall())

    return out
