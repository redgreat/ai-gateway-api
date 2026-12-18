"""渠道探测：对 ACTIVE 渠道执行测连，刷新 last_test_*（独立连接，不复用请求池）。"""

from __future__ import annotations

from lunz.http import create_client

from app.config import get_settings
from app.crypto import decode_master_key, decrypt_secret
from app.gateway.executor import upstream_url
from app.repositories import channels_repo


async def run_probe() -> dict[str, int]:
    from lunz.db.pool import create_pool

    settings = get_settings()
    master_key = decode_master_key(settings.security.channel_secret_key)
    stats = {"total": 0, "ok": 0, "failed": 0}
    pool = create_pool(settings.database.dsn, min_size=1, max_size=2)
    timeout_ms = settings.worker.probe_timeout_ms
    try:
        async with pool.connection() as conn, conn.transaction():
            cur = await conn.execute(
                "SELECT id, base_url, secret_ciphertext, secret_key_version FROM channels WHERE deleted IS FALSE AND admin_status = 'ACTIVE'"
            )
            rows = list(await cur.fetchall())
        client = create_client(timeout_read=timeout_ms / 1000, timeout_connect=min(3.0, timeout_ms / 1000))
        try:
            for row in rows:
                stats["total"] += 1
                try:
                    plaintext = decrypt_secret(
                        bytes(row["secret_ciphertext"]), master_key, key_version=int(row["secret_key_version"])
                    )
                    response = await client.get(
                        upstream_url(str(row["base_url"]), "/v1/models"),
                        headers={"Authorization": f"Bearer {plaintext}"},
                    )
                    ok = response.status_code == 200
                    error = None if ok else f"HTTP {response.status_code}"
                except Exception as exc:  # noqa: BLE001
                    ok = False
                    error = type(exc).__name__
                stats["ok" if ok else "failed"] += 1
                async with pool.connection() as conn, conn.transaction():
                    await channels_repo.record_test_result(conn, str(row["id"]), ok=ok, error=error)
        finally:
            await client.aclose()
    finally:
        await pool.close()
    return stats
