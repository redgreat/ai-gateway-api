"""E2E 调用链路实测（真实 FAT 环境 + mock 上游，全真除真实 LLM）。

前置：api 已通过 dev.ps1 运行（加载最新代码）。
流程：启动 mock 上游 → 真实 DB 种子（渠道/模型/别名/系统/Key）→ 快照生效
→ Bearer Key 调 /v1/chat/completions → 校验响应 → 校验调用日志落库。

用法：uv run python scripts/e2e_invoke_smoke.py [--cleanup]
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import urllib.error
import urllib.request

sys.path.insert(0, ".")
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

MOCK_PORT = 9797
UPSTREAM_BASE = f"http://127.0.0.1:{MOCK_PORT}/v1"
ALIAS = "gpt-e2e_smoke"


async def seed(settings) -> dict:
    import psycopg
    from psycopg.rows import dict_row

    from app.crypto import decode_master_key
    from app.services import channels_service, keys_service, models_service, pricing_service, systems_service

    conn = await psycopg.AsyncConnection.connect(settings.database.dsn, autocommit=False, row_factory=dict_row)
    try:
        cur = await conn.execute("SELECT id FROM staff WHERE zr_employee_no = 'ZR00000001' AND deleted IS FALSE")
        row = await cur.fetchone()
        if row:
            operator = row["id"]
        else:
            cur = await conn.execute(
                "INSERT INTO staff (zr_employee_no, name) VALUES ('ZR00000001', 'e2e-op') RETURNING id"
            )
            operator = (await cur.fetchone())["id"]

        # 幂等：清掉旧的 e2e 种子（无物理外键，按引用顺序删，避免孤儿行污染快照）
        await conn.execute(
            """DELETE FROM model_upstream_routes WHERE
               channel_model_id IN (SELECT id FROM channel_models WHERE channel_id IN
                   (SELECT id FROM channels WHERE name = 'ch-e2e_smoke'))
               OR alias_id IN (SELECT id FROM model_aliases WHERE alias = %s)""",
            (ALIAS,),
        )
        await conn.execute(
            "DELETE FROM channel_models WHERE channel_id IN (SELECT id FROM channels WHERE name = 'ch-e2e_smoke')"
        )
        await conn.execute("DELETE FROM channels WHERE name = 'ch-e2e_smoke'")
        await conn.execute("DELETE FROM model_aliases WHERE alias = %s", (ALIAS,))
        await conn.execute("DELETE FROM api_keys WHERE name = 'e2e_smoke-key'")
        await conn.execute("DELETE FROM integrated_systems WHERE system_code = 'e2e_smoke'")
        await conn.execute(
            "DELETE FROM price_policy_versions"
            " WHERE policy_id IN (SELECT id FROM price_policies WHERE name = 'e2e计价')"
        )
        await conn.execute("DELETE FROM price_policies WHERE name = 'e2e计价'")

        channel = await channels_service.create_channel(
            conn,
            values={
                "name": "ch-e2e_smoke",
                "protocol": "OPENAI_COMPATIBLE",
                "base_url": UPSTREAM_BASE,
                "secret": "sk-mock-upstream",
            },
            master_key=decode_master_key(settings.security.channel_secret_key),
            operator_id=operator,
        )
        await conn.execute("UPDATE channels SET last_test_ok = TRUE WHERE id = %s", (channel["id"],))
        await channels_service.activate_channel(conn, str(channel["id"]), operator_id=operator)
        model = await channels_service.add_channel_model(
            conn,
            str(channel["id"]),
            values={"upstream_model": "mock-model-1", "modality": "CHAT", "capabilities": {"stream": True}},
            operator_id=operator,
        )
        policy = await pricing_service.create_policy(
            conn,
            values={
                "name": "e2e计价",
                "periods": [
                    {"day_type": "ALL", "start_min": 0, "end_min": 1440, "input_price": 10.0, "output_price": 30.0}
                ],
            },
            operator_id=operator,
        )
        await pricing_service.publish_policy(conn, str(policy["id"]), version=0, operator_id=operator)
        alias = await models_service.create_alias(
            conn, values={"alias": ALIAS, "modality": "CHAT", "price_policy_id": policy["id"]}, operator_id=operator
        )
        await models_service.add_route(
            conn, str(alias["id"]), values={"channel_model_id": model["id"]}, operator_id=operator
        )
        await models_service.publish_alias(conn, str(alias["id"]), operator_id=operator)
        system = await systems_service.create_system(
            conn,
            values={"system_code": "e2e_smoke", "name": "E2E冒烟", "access_mode": "HTTP"},
            operator_id=operator,
        )
        key = await keys_service.create_key(
            conn,
            values={
                "name": "e2e_smoke-key",
                "key_type": "MODEL",
                "owner_type": "SYSTEM",
                "bound_system_id": system["id"],
            },
            pepper=settings.security.api_key_pepper,
            key_prefix=settings.security.key_prefix,
            operator_id=operator,
        )
        await conn.commit()
        return {"operator": operator, "channel": channel, "alias": alias, "system": system, "key": key}
    finally:
        await conn.close()


def invoke(key_plaintext: str, stream: bool = False) -> tuple[int, str]:
    body = json.dumps(
        {
            "model": ALIAS,
            "messages": [{"role": "user", "content": "hi"}],
            "stream": stream,
        }
    ).encode()
    req = urllib.request.Request(
        "http://127.0.0.1:8080/v1/chat/completions",
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key_plaintext}",
            "X-GW-System": "e2e_smoke",
            "X-GW-Module": "smoke",
            "X-GW-User": "zr00000001",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:  # noqa: S310 - 固定 localhost 联调地址
            return resp.status, resp.read().decode()[:400]
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:400]


async def main() -> int:
    from app.config import get_settings

    settings = get_settings()

    mock = subprocess.Popen(  # noqa: S603,ASYNC220 - 同步拉起伴生 mock 进程，生命周期随脚本
        [sys.executable, "scripts/mock_upstream.py", str(MOCK_PORT)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        await asyncio.sleep(1.0)
        print("== 种子入库 ==")
        seeded = await seed(settings)
        plaintext = seeded["key"]["plaintext"]
        print(f"channel={seeded['channel']['id']} alias={ALIAS} key={plaintext[:14]}...")

        print("== 等快照生效（NOTIFY + 轮询余量）==")
        await asyncio.sleep(3.0)

        print("== 非流式调用 ==")
        status, body = invoke(plaintext)
        print(f"HTTP {status}: {body[:200]}")
        ok_nonstream = status == 200 and "mock" in body

        print("== 流式调用 ==")
        status2, body2 = invoke(plaintext, stream=True)
        print(f"HTTP {status2}: {body2[:200]}")
        ok_stream = status2 == 200 and "data:" in body2

        print("== 错误场景：无 Key ==")
        status3, body3 = invoke("sk-gw-nonexistent")
        print(f"HTTP {status3}: {body3[:150]}")
        ok_auth = status3 == 401

        await asyncio.sleep(3.0)  # 等 sink 落库

        print("== 调用日志落库校验 ==")
        import psycopg

        conn = await psycopg.AsyncConnection.connect(settings.database.dsn, autocommit=True)
        cur = await conn.execute(
            "SELECT count(*), count(*) FILTER (WHERE status = 'SUCCESS') FROM model_call_logs"
            " WHERE system_code = 'e2e_smoke' AND created_at > now() - interval '5 minutes'"
        )
        row = await cur.fetchone()
        total, success = int(row[0]), int(row[1])
        print(f"近 5 分钟 e2e_smoke 日志：total={total} success={success}")
        await conn.close()
        ok_logs = total >= 2 and success >= 1

        print()
        results = {
            "非流式调用": ok_nonstream,
            "流式调用": ok_stream,
            "非法Key拦截": ok_auth,
            "日志落库": ok_logs,
        }
        for name, flag in results.items():
            print(f"  [{'PASS' if flag else 'FAIL'}] {name}")
        return 0 if all(results.values()) else 1
    finally:
        mock.terminate()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
