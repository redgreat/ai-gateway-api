"""E2E 调用链路实测（真实 FAT 环境 + mock 上游，全真除真实 LLM）。

前置：api 已通过 dev.ps1 运行（加载最新代码）。
流程：启动 mock 上游 → 真实 DB 种子（渠道/模型/别名/系统/Key）→ 快照生效
→ Bearer Key 调 /v1/chat/completions → 校验响应 → 校验调用日志落库。

迭代二新增场景：附件 data URI 透传+暂存、X-GW-Attachments/Ext-* 头落痕、
INTERNAL_SERVICE Key 禁调、IP 白名单放行/拦截。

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
# 1x1 红色像素 PNG（最小合法 data URI 附件）
TINY_PNG_DATA_URI = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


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
        await conn.execute("DELETE FROM api_keys WHERE name LIKE 'e2e_smoke-key%'")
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
        key_common = {
            "pepper": settings.security.api_key_pepper,
            "key_prefix": settings.security.key_prefix,
            "operator_id": operator,
        }
        key = await keys_service.create_key(
            conn,
            values={"name": "e2e_smoke-key", "key_type": "MODEL", "owner_type": "SYSTEM"},
            **key_common,
        )
        # 迭代二：内部服务 Key（禁调模型）
        key_internal = await keys_service.create_key(
            conn,
            values={"name": "e2e_smoke-key-internal", "key_type": "INTERNAL_SERVICE", "owner_type": "SYSTEM"},
            **key_common,
        )
        # 迭代二：IP 白名单 Key（127.0.0.1 不在名单 → 应 403）
        key_ip_deny = await keys_service.create_key(
            conn,
            values={
                "name": "e2e_smoke-key-ipdeny",
                "key_type": "MODEL",
                "owner_type": "SYSTEM",
                "allowed_ips": ["10.99.0.0/16"],
            },
            **key_common,
        )
        # 迭代二：IP 白名单 Key（含 127.0.0.1 → 应放行）
        key_ip_allow = await keys_service.create_key(
            conn,
            values={
                "name": "e2e_smoke-key-ipallow",
                "key_type": "MODEL",
                "owner_type": "SYSTEM",
                "allowed_ips": ["127.0.0.1/32"],
            },
            **key_common,
        )
        await conn.commit()
        return {
            "operator": operator,
            "channel": channel,
            "alias": alias,
            "system": system,
            "key": key,
            "key_internal": key_internal,
            "key_ip_deny": key_ip_deny,
            "key_ip_allow": key_ip_allow,
        }
    finally:
        await conn.close()


def invoke(
    key_plaintext: str,
    stream: bool = False,
    drop_headers: tuple = (),
    extra_headers: dict | None = None,
    with_image: bool = False,
) -> tuple[int, str]:
    content: list[dict] | str
    if with_image:
        content = [
            {"type": "text", "text": "看图说话"},
            {"type": "image_url", "image_url": {"url": TINY_PNG_DATA_URI}},
        ]
    else:
        content = "hi"
    body = json.dumps({"model": ALIAS, "messages": [{"role": "user", "content": content}], "stream": stream}).encode()
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {key_plaintext}",
        "X-GW-System": "e2e_smoke",
        "X-GW-Module": "smoke",
        "X-GW-User": "zr00000001",
        "X-GW-User-Name": "%E5%BC%A0%E4%B8%89",  # 张三（HTTP 头 ASCII-only，中文须百分号编码）
        "X-GW-Sdk-Version": "0.1.0",
    }
    for h in drop_headers:
        headers.pop(h, None)
    if extra_headers:
        headers.update(extra_headers)
    req = urllib.request.Request(
        "http://127.0.0.1:8080/v1/chat/completions",
        data=body,
        headers=headers,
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
    results: dict[str, bool] = {}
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
        results["非流式调用"] = status == 200 and "mock" in body

        print("== 流式调用 ==")
        status2, body2 = invoke(plaintext, stream=True)
        print(f"HTTP {status2}: {body2[:200]}")
        results["流式调用"] = status2 == 200 and "data:" in body2

        print("== 错误场景：无 Key ==")
        status3, body3 = invoke("sk-gw-nonexistent")
        print(f"HTTP {status3}: {body3[:150]}")
        results["非法Key拦截"] = status3 == 401

        print("== 契约场景：缺 sdk_version → 400（永远必传）==")
        status4, body4 = invoke(plaintext, drop_headers=("X-GW-Sdk-Version",))
        print(f"HTTP {status4}: {body4[:150]}")
        results["sdk_version必传"] = status4 == 400 and "sdk_version" in body4

        print("== 契约场景：缺 user → 400（默认契约 module+user 必传）==")
        status5, body5 = invoke(plaintext, drop_headers=("X-GW-User",))
        print(f"HTTP {status5}: {body5[:150]}")
        results["契约user必传"] = status5 == 400 and "user" in body5

        print("== 迭代二：INTERNAL_SERVICE Key 禁调模型 → 403 ==")
        status6, body6 = invoke(seeded["key_internal"]["plaintext"])
        print(f"HTTP {status6}: {body6[:150]}")
        results["内部服务Key禁调"] = status6 == 403 and "KEY_TYPE_FORBIDDEN" in body6

        print("== 迭代二：IP 白名单拦截（127.0.0.1 不在 10.99.0.0/16）→ 403 ==")
        status7, body7 = invoke(seeded["key_ip_deny"]["plaintext"])
        print(f"HTTP {status7}: {body7[:150]}")
        results["IP白名单拦截"] = status7 == 403 and "KEY_IP_FORBIDDEN" in body7

        print("== 迭代二：IP 白名单放行（127.0.0.1/32）→ 200 ==")
        status8, body8 = invoke(seeded["key_ip_allow"]["plaintext"])
        print(f"HTTP {status8}: {body8[:150]}")
        results["IP白名单放行"] = status8 == 200

        print("== 迭代二：附件 data URI 调用（透传+暂存）+ X-GW-Attachments/Ext 头 ==")
        status9, body9 = invoke(
            plaintext,
            with_image=True,
            extra_headers={
                "X-GW-Attachments": "image",
                "X-GW-Ext-Biz-Scene": "e2e-smoke",
            },
        )
        print(f"HTTP {status9}: {body9[:200]}")
        results["附件调用透传"] = status9 == 200

        await asyncio.sleep(3.0)  # 等 sink 落库

        print("== 调用日志落库校验 ==")
        import psycopg
        from psycopg.rows import dict_row as _dr

        conn = await psycopg.AsyncConnection.connect(settings.database.dsn, autocommit=True, row_factory=_dr)
        cur = await conn.execute(
            "SELECT count(*) AS total, count(*) FILTER (WHERE status = 'SUCCESS') AS success FROM model_call_logs"
            " WHERE system_code = 'e2e_smoke' AND created_at > now() - interval '5 minutes'"
        )
        row = await cur.fetchone()
        total, success = int(row["total"]), int(row["success"])
        print(f"近 5 分钟 e2e_smoke 日志：total={total} success={success}")
        results["日志落库"] = total >= 2 and success >= 1

        cur = await conn.execute(
            "SELECT user_name FROM system_users WHERE system_code = 'e2e_smoke' AND login_name = 'zr00000001'"
        )
        user_row = await cur.fetchone()
        print(f"system_users 捕获：{dict(user_row) if user_row else None}")
        cur = await conn.execute(
            "SELECT module FROM system_modules WHERE system_code = 'e2e_smoke' AND module = 'smoke'"
        )
        module_row = await cur.fetchone()
        print(f"system_modules 捕获：{dict(module_row) if module_row else None}")
        results["使用人捕获(含中文解码)"] = (
            user_row is not None and user_row["user_name"] == "张三" and module_row is not None
        )

        cur = await conn.execute(
            "SELECT user_name FROM model_call_logs WHERE system_code = 'e2e_smoke'"
            " AND created_at > now() - interval '5 minutes' LIMIT 1"
        )
        log_row = await cur.fetchone()
        print(f"日志 user_name 列：{log_row['user_name'] if log_row else None}")
        results["日志user_name"] = log_row is not None and log_row["user_name"] == "张三"

        # 迭代二：附件落痕（attachments 列非空 + sha256 摘要键）与 ext 留痕
        cur = await conn.execute(
            "SELECT attachments, ext FROM model_call_logs WHERE system_code = 'e2e_smoke'"
            " AND attachments IS NOT NULL AND created_at > now() - interval '5 minutes'"
            " ORDER BY created_at DESC LIMIT 1"
        )
        att_row = await cur.fetchone()
        if att_row:
            atts = att_row["attachments"] or []
            ext = att_row["ext"] or {}
            print(f"附件留痕：{len(atts)} 个，首个 keys={sorted(atts[0].keys()) if atts else []}")
            print(f"ext 留痕：{ext}")
            has_digest = bool(atts) and bool(atts[0].get("sha256"))
            results["附件留痕(摘要键)"] = has_digest
            results["ext扩展头留痕"] = ext.get("biz-scene") == "e2e-smoke"
        else:
            print("附件留痕：未找到附件日志行")
            results["附件留痕(摘要键)"] = False
            results["ext扩展头留痕"] = False
        await conn.close()

        print()
        for name, flag in results.items():
            print(f"  [{'PASS' if flag else 'FAIL'}] {name}")
        return 0 if all(results.values()) else 1
    finally:
        mock.terminate()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
