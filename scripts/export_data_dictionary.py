"""导出数据字典 markdown：真实库 → docs/数据字典.md。

用法：uv run python scripts/export_data_dictionary.py [输出路径]
内容：表汇总（备注/量级）→ 逐表字段详情（类型/可空/默认/备注）→ 索引 → 视图 → 函数过程。
事实源为数据库目录本身（COMMENT 即文档），每次结构迁移后可重新生成。
"""

from __future__ import annotations

import asyncio
import sys
from datetime import UTC, datetime
from pathlib import Path

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

import psycopg
import psycopg.rows

from app.config import get_settings

TABLES_SQL = """
SELECT c.relname, obj_description(c.oid) AS comment, c.relkind,
       (SELECT count(*) FROM pg_attribute a WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped) AS cols
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
  AND c.relname NOT LIKE 'procrastinate%'
  AND c.relname NOT LIKE 'model_call_logs_y%'
  AND c.relname <> 'model_call_logs_default'
ORDER BY c.relname
"""

COLS_SQL = """
SELECT a.attname, format_type(a.atttypid, a.atttypmod) AS type, a.attnotnull,
       pg_get_expr(d.adbin, d.adrelid) AS default_val,
       col_description(a.attrelid, a.attnum) AS comment
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
JOIN pg_attribute a ON a.attrelid = c.oid
LEFT JOIN pg_attrdef d ON d.adrelid = c.oid AND d.adnum = a.attnum
WHERE n.nspname = 'public' AND c.relname = %s
  AND a.attnum > 0 AND NOT a.attisdropped
ORDER BY a.attnum
"""

INDEX_SQL = """
SELECT i.indexrelid::regclass::text AS idx_name, pg_get_indexdef(i.indexrelid) AS idx_def,
       obj_description(i.indexrelid) AS idx_comment
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
JOIN pg_index i ON i.indrelid = c.oid
WHERE n.nspname = 'public' AND c.relname = %s
ORDER BY i.indexrelid::regclass::text
"""

VIEWS_SQL = """
SELECT c.relname, obj_description(c.oid) AS v_comment, pg_get_viewdef(c.oid) AS v_def
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relkind = 'v'
ORDER BY c.relname
"""

FUNCS_SQL = """
SELECT p.proname, pg_get_function_arguments(p.oid) AS f_args, obj_description(p.oid) AS f_comment,
       CASE p.prokind WHEN 'f' THEN '函数' WHEN 'p' THEN '过程' END AS f_kind
FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
WHERE n.nspname = 'public' AND p.prokind IN ('f', 'p') AND p.proname NOT LIKE 'procrastinate%'
ORDER BY p.proname
"""


def esc(text: str | None) -> str:
    if not text:
        return ""
    return text.replace("|", r"\|").replace("\n", " ")


async def main() -> None:
    out_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("docs/数据字典.md")
    cfg = get_settings()
    conn = await psycopg.AsyncConnection.connect(cfg.database.dsn, row_factory=psycopg.rows.dict_row)

    lines: list[str] = []
    lines.append("# 数据字典 — aigateway")
    lines.append("")
    stamp = datetime.now(UTC).strftime("%Y-%m-%d")
    lines.append(f"> 自动生成：uv run python scripts/export_data_dictionary.py（{stamp} 重新生成）")
    lines.append("> 事实源：数据库目录 COMMENT。结构变更后重跑生成脚本，禁止手改本文件。")
    lines.append("")

    cur = await conn.execute(TABLES_SQL)
    tables = await cur.fetchall()
    lines.append("## 表汇总")
    lines.append("")
    lines.append("| 表 | 说明 | 列数 |")
    lines.append("| --- | --- | --- |")
    for t in tables:
        lines.append(f"| [{t['relname']}](#{t['relname']}) | {esc(t['comment'])} | {t['cols']} |")
    lines.append("")

    for t in tables:
        name = t["relname"]
        lines.append(f"## {name}")
        lines.append("")
        lines.append(f"> {esc(t['comment'])}")
        lines.append("")
        lines.append("| 列 | 类型 | 可空 | 默认 | 说明 |")
        lines.append("| --- | --- | --- | --- | --- |")
        cur = await conn.execute(COLS_SQL, (name,))
        for col in await cur.fetchall():
            nullable = "NO" if col["attnotnull"] else "YES"
            default = esc(col["default_val"]) or "—"
            row = f"| {col['attname']} | {col['type']} | {nullable} | {default} | {esc(col['comment'])} |"
        lines.append(row)
        lines.append("")
        cur = await conn.execute(INDEX_SQL, (name,))
        idx = await cur.fetchall()
        if idx:
            lines.append("索引：")
            lines.append("")
            for i in idx:
                comment = f" — {esc(i['idx_comment'])}" if i["idx_comment"] else ""
                lines.append(f"- `{i['idx_name']}`{comment}")
            lines.append("")

    cur = await conn.execute(VIEWS_SQL)
    views = await cur.fetchall()
    lines.append("## 视图")
    lines.append("")
    lines.append("| 视图 | 说明 |")
    lines.append("| --- | --- |")
    for v in views:
        lines.append(f"| {v['relname']} | {esc(v['v_comment'])} |")
    lines.append("")

    cur = await conn.execute(FUNCS_SQL)
    funcs = await cur.fetchall()
    lines.append("## 函数与过程")
    lines.append("")
    lines.append("| 对象 | 类型 | 入参 | 说明 |")
    lines.append("| --- | --- | --- | --- |")
    for f in funcs:
        args = esc(f["f_args"]) or "—"
        lines.append(f"| {f['proname']} | {f['f_kind']} | {args} | {esc(f['f_comment'])} |")
    lines.append("")

    await conn.close()
    out_path.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    print(f"written {out_path}: {len(tables)} tables, {len(views)} views, {len(funcs)} funcs")


asyncio.run(main())
