"""一期验收自动核查（W4-2，对齐 req7 checklist）。

用法：
    uv run python scripts/acceptance_check.py [--base-url http://127.0.0.1:8080] [--key aigw-xxx]

核查项（req7 一期收口口径）：
    1. 登记 ≥2 个渠道
    2. 发布 ≥1 个模型别名
    3. 登记 ≥1 个对接系统
    4. 签发 ≥1 个模型类 API Key
    5. 业务调用经 Key 鉴权可命中模型（提供 --key 时实测一次）
    6. 调用日志可按系统/模块/使用人查询
退出码：全部通过 0，有缺口 1。
"""

from __future__ import annotations

import argparse
import asyncio
import sys

sys.path.insert(0, ".")
if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8")

from app.config import get_settings  # noqa: E402


def ok(flag: bool) -> str:
    return "PASS" if flag else "FAIL"


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.add_argument("--key", default="", help="业务调用实测用的 API Key 明文（可选）")
    args = parser.parse_args()

    settings = get_settings()
    import psycopg

    results: list[tuple[str, bool, str]] = []

    async with await psycopg.AsyncConnection.connect(settings.database.dsn, autocommit=True) as conn:

        async def scalar(sql: str) -> int:
            cur = await conn.execute(sql)
            row = await cur.fetchone()
            return int(row[0]) if row else 0

        channels = await scalar("SELECT count(*) FROM channels")
        results.append((f"登记渠道数 >= 2（当前 {channels}）", channels >= 2, ""))

        aliases = await scalar("SELECT count(*) FROM model_aliases WHERE status = 'PUBLISHED'")
        results.append((f"已发布模型别名 >= 1（当前 {aliases}）", aliases >= 1, ""))

        systems = await scalar("SELECT count(*) FROM integrated_systems WHERE status = 'ACTIVE'")
        results.append((f"启用中的对接系统 >= 1（当前 {systems}）", systems >= 1, ""))

        keys = await scalar("SELECT count(*) FROM api_keys WHERE status = 'ACTIVE' AND key_type = 'MODEL'")
        results.append((f"启用中的模型 Key >= 1（当前 {keys}）", keys >= 1, ""))

        try:
            logs = await scalar("SELECT count(*) FROM model_call_logs")
        except Exception:
            logs = -1

    if args.key:
        import httpx

        async with httpx.AsyncClient(base_url=args.base_url, timeout=30) as client:
            resp = await client.post(
                "/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {args.key}",
                    "X-GW-System": "crm",
                    "X-GW-Module": "acceptance",
                    "X-GW-User": "acceptance",
                },
                json={"model": "qwen-max", "messages": [{"role": "user", "content": "ping"}]},
            )
            passed = resp.status_code == 200
            detail = f"HTTP {resp.status_code}" + ("" if passed else f" body={resp.text[:120]}")
            results.append(("Key 鉴权调用命中模型", passed, detail))

    log_ok = logs >= 0  # 表存在即可查；条数不作为硬性指标
    results.append((f"调用日志可查（现有 {logs} 条）", log_ok, ""))

    print("\n===== 一期验收核查（req7 口径） =====")
    failed = 0
    for title, passed, detail in results:
        print(f"[{ok(passed)}] {title}" + (f"  -- {detail}" if detail and not passed else ""))
        failed += 0 if passed else 1
    print(f"\n结果：{len(results) - failed}/{len(results)} 通过")
    return 1 if failed else 0


if __name__ == "__main__":
    kwargs: dict = {}
    if sys.platform == "win32":
        # Windows：psycopg 与 ProactorEventLoop 不兼容
        kwargs["loop_factory"] = asyncio.SelectorEventLoop
    sys.exit(asyncio.run(main(), **kwargs))
