"""数据库对象备注强制规则（DBFirst 铁律，违例即失败）。

规则（PostgreSQL数据库规范.md §1）：
- 所有对象必须有中文 COMMENT：表（含分区父子）、列、视图、视图列、序列、业务函数/过程；
- 唯一豁免：procrastinate 框架内部对象（第三方，不归我们管）；
- 该测试在真实迁移后的库上跑，新加任何对象漏备注立即红。
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.realpg

_FRAMEWORK_PREFIXES = ("procrastinate",)


async def _fetch_missing(conn, sql: str) -> list[str]:
    cur = await conn.execute(sql)
    rows = await cur.fetchall()
    out = []
    for r in rows:
        first = next(iter(r.values())) if hasattr(r, "values") else r[0]
        out.append(str(first))
    return out


@pytest.fixture()
async def conn(db_pool, migrated_dsn):
    async with db_pool.connection() as connection:
        yield connection


class TestCommentCoverage:
    async def test_tables_commented(self, conn):
        rows = await _fetch_missing(
            conn,
            """
            SELECT c.relname FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
              AND c.relname NOT LIKE 'procrastinate%'
              AND obj_description(c.oid) IS NULL
            """,
        )
        assert rows == [], f"表缺备注: {rows}"

    async def test_columns_commented(self, conn):
        rows = await _fetch_missing(
            conn,
            """
            SELECT c.relname || '.' || a.attname FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            JOIN pg_attribute a ON a.attrelid = c.oid
            WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
              AND c.relname NOT LIKE 'procrastinate%'
              AND a.attnum > 0 AND NOT a.attisdropped
              AND col_description(c.oid, a.attnum) IS NULL
            """,
        )
        assert rows == [], f"列缺备注: {rows}"

    async def test_views_commented(self, conn):
        rows = await _fetch_missing(
            conn,
            """
            SELECT c.relname FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relkind = 'v'
              AND obj_description(c.oid) IS NULL
            """,
        )
        assert rows == [], f"视图缺备注: {rows}"

    async def test_view_columns_commented(self, conn):
        """视图列不继承基表备注——历史上 149 个全漏的重灾区。"""
        rows = await _fetch_missing(
            conn,
            """
            SELECT c.relname || '.' || a.attname FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            JOIN pg_attribute a ON a.attrelid = c.oid
            WHERE n.nspname = 'public' AND c.relkind = 'v'
              AND a.attnum > 0 AND NOT a.attisdropped
              AND col_description(c.oid, a.attnum) IS NULL
            """,
        )
        assert rows == [], f"视图列缺备注: {rows}"

    async def test_sequences_commented(self, conn):
        rows = await _fetch_missing(
            conn,
            """
            SELECT c.relname FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relkind = 'S'
              AND c.relname NOT LIKE 'procrastinate%'
              AND obj_description(c.oid) IS NULL
            """,
        )
        assert rows == [], f"序列缺备注: {rows}"

    async def test_functions_commented(self, conn):
        """业务函数/过程（fn_*/proc_*）必须有备注；框架内部函数豁免。"""
        rows = await _fetch_missing(
            conn,
            """
            SELECT p.proname FROM pg_proc p
            JOIN pg_namespace n ON n.oid = p.pronamespace
            WHERE n.nspname = 'public' AND p.prokind IN ('f', 'p')
              AND p.proname NOT LIKE 'procrastinate%'
              AND obj_description(p.oid) IS NULL
            """,
        )
        assert rows == [], f"函数/过程缺备注: {rows}"


class TestIndexHygiene:
    async def test_no_redundant_prefix_indexes(self, conn):
        """冗余索引哨兵：被同表另一索引最左前缀覆盖的索引不允许存在（历史上出现两例）。"""
        rows = await _fetch_missing(
            conn,
            """
            WITH idx AS (
                SELECT i.indrelid, i.indexrelid::regclass::text AS name,
                       (SELECT array_agg(a.attname ORDER BY k.n)
                          FROM unnest(i.indkey) WITH ORDINALITY AS k(attnum, n)
                          JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = k.attnum) AS cols,
                       ix.indisunique
                FROM pg_index i JOIN pg_index ix ON ix.indexrelid = i.indexrelid
                JOIN pg_class c ON c.oid = i.indrelid
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public'
            )
            SELECT a.name || ' covered-by ' || b.name
            FROM idx a JOIN idx b ON a.indrelid = b.indrelid AND a.name <> b.name
            WHERE b.cols[1:array_length(a.cols, 1)] = a.cols
              AND array_length(a.cols, 1) < array_length(b.cols, 1)
              AND b.indisunique  -- 被唯一索引覆盖才报（保守起点）
            """,
        )
        # 该查询为保守启发式：仅精确前缀命中才报，误报时可个案豁免
        assert rows == [], f"疑似冗余索引: {rows}"

    async def test_partition_keyset_index_exists(self, conn):
        """日志主表必须有 (created_at, id) btree——keyset 分页依赖可排序索引。"""
        cur = await conn.execute(
            """
            SELECT count(*) AS n FROM pg_index i
            JOIN pg_class c ON c.oid = i.indrelid
            WHERE c.relname = 'model_call_logs'
              AND i.indexrelid::regclass::text = 'idx_model_call_logs_created_id'
            """
        )
        row = await cur.fetchone()
        assert row["n"] >= 1, "model_call_logs 缺 idx_model_call_logs_created_id"
