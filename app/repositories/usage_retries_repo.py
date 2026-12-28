"""日志与失败用量同事务写入，跨进程按租约领取补记。"""

from typing import Any

from lunz.db import jsonb
from lunz.db.pool import DictConnection


async def save(conn: DictConnection, row: dict[str, Any], rules: list[dict[str, Any]]) -> None:
    await conn.execute(
        """INSERT INTO usage_retries (event_id, occurred_at, rules, tokens, cost)
           VALUES (%s, %s, %s, %s, %s) ON CONFLICT (event_id) DO NOTHING""",
        (
            row["ext"]["settlement_id"],
            row["created_at"],
            jsonb(rules),
            row.get("total_tokens") or 0,
            row.get("total_cost") or 0,
        ),
    )


async def claim(conn: DictConnection, limit: int) -> list[dict[str, Any]]:
    cur = await conn.execute(
        """UPDATE usage_retries SET retry_at = now() + interval '30 seconds'
           WHERE event_id IN (
               SELECT event_id FROM usage_retries WHERE retry_at <= now()
               ORDER BY retry_at LIMIT %s FOR UPDATE SKIP LOCKED
           ) RETURNING event_id, occurred_at, rules, tokens, cost""",
        (limit,),
    )
    return list(await cur.fetchall())


async def complete(conn: DictConnection, ids: list[Any]) -> None:
    await conn.execute("DELETE FROM usage_retries WHERE event_id = ANY(%s)", (ids,))
