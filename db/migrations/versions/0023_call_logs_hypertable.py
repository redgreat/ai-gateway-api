"""0023 model_call_logs 转为 TimescaleDB hypertable（扩展可用时）

Revision ID: 0023
Down revision: 0022

目标：把调用日志从「原生按月 RANGE 分区 + worker 手动建/删分区」升级为
TimescaleDB hypertable（自动分块 + 向量化聚合 + chunk 裁剪），历史数据原地保留。

设计纪律：
- 扩展缺失（本地/测试 pgserver 无 TimescaleDB）时整段跳过，表结构保持原生分区不变，
  保证 `uv run pytest` 全绿；生产 RDS 已装扩展则执行转换。
- 保留全部历史数据：新表以 LIKE 复制列定义，OVERRIDING SYSTEM VALUE 保留原 id，
  数据条数与时间范围不变。
- 主键 (id, created_at) 已含时间列，满足 hypertable 唯一索引约束。
- 统计函数 fn_get* 以表名引用 model_call_logs，换名后自动指向 hypertable，无需重建。
- 压缩/连续聚合属 TSL 许可功能，阿里云 RDS 装的是 Apache 版（license=apache），
  不可用；脚本内以注释放置启用模板，升级 TSL 版后手工放开即可。
- 保留策略用 drop_chunks（Apache 版可用），worker 侧改用 hypertable 分支。

不可逆提示：downgrade 会把 hypertable 还原为原生分区表，同样保留数据。
"""

from __future__ import annotations

from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None

# 列顺序与 call_logs_repo.LOG_COLS / 0005 建表一致（42 列，含 0011/0017 追加列）
_COLS = (
    "id, created_at, request_id, finished_at, api_key_id, key_prefix, alias, alias_revision_no, "
    "channel_id, channel_model_id, upstream_model, attempts, endpoint, is_stream, system_code, module, "
    "user_login, user_name, source_missing, trace_id, is_retry, sdk_version, client_ip, attachments, ext, "
    "status, http_status, error_code, error_message, reject_layer, prompt_tokens, completion_tokens, "
    "cached_tokens, total_tokens, usage_source, latency_ms, ttft_ms, price_version_id, input_cost, "
    "output_cost, total_cost, cost_status"
)

# 索引名在 schema 内全局唯一：新表先加 suffix 建，旧表换名腾出正式名后再 RENAME。
_INDEXES = (
    ("idx_model_call_logs_created_id", "(created_at, id)", ""),
    ("idx_model_call_logs_system", "(system_code, created_at)", ""),
    ("idx_model_call_logs_key", "(api_key_id, created_at)", ""),
    ("idx_model_call_logs_alias", "(alias, created_at)", ""),
    ("idx_model_call_logs_user", "(user_login, created_at)", ""),
    ("idx_model_call_logs_request", "(request_id)", ""),
    ("idx_model_call_logs_trace", "(trace_id)", ""),
    ("idx_model_call_logs_pending_review", "(created_at DESC, id)", " WHERE cost_status = 'PENDING_REVIEW'"),
    ("idx_model_call_logs_created", "USING BRIN (created_at)", ""),
)


def _has_timescale() -> bool:
    """当前库是否装了 TimescaleDB 扩展。"""
    conn = op.get_bind()
    row = conn.exec_driver_sql(
        "SELECT 1 FROM pg_extension WHERE extname = 'timescaledb'"
    ).fetchone()
    return row is not None


def _build_indexes(table: str, suffix: str) -> None:
    """在表上建索引，名字加 suffix 避免与在役表冲突。"""
    for name, cols, where in _INDEXES:
        op.execute(f"CREATE INDEX {name}{suffix} ON {table} {cols}{where}")


def _rename_indexes(suffix: str) -> None:
    for name, _cols, _where in _INDEXES:
        op.execute(f"ALTER INDEX {name}{suffix} RENAME TO {name}")


_VIEW = "v_call_log_list"

# 视图重建 SQL（与 0006 保持一致；FROM model_call_logs 换名后自动指向 hypertable）
_VIEW_SQL = """
CREATE VIEW v_call_log_list AS
SELECT
    l.id, l.created_at, l.request_id, l.trace_id,
    l.system_code, l.module, l.user_login,
    l.alias, l.upstream_model, l.is_stream,
    l.status, l.http_status, l.error_code, l.error_message, l.reject_layer,
    l.prompt_tokens, l.completion_tokens, l.cached_tokens, l.total_tokens,
    l.latency_ms, l.ttft_ms, l.attempts, l.sdk_version, l.client_ip, l.key_prefix,
    l.is_retry, l.finished_at
FROM model_call_logs l
"""


def _drop_view_keep_comments() -> None:
    """DROP 视图前把列/表注释存入临时表，供重建后恢复（满足 test_db_comments）。"""
    op.execute("""
CREATE TEMP TABLE _ts_view_comments ON COMMIT DROP AS
SELECT c.relname AS obj_name, a.attname AS col_name, col_description(c.oid, a.attnum) AS cmt
FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid
WHERE c.oid = 'v_call_log_list'::regclass AND a.attnum > 0 AND NOT a.attisdropped
  AND col_description(c.oid, a.attnum) IS NOT NULL;
""")
    op.execute(f"DROP VIEW {_VIEW}")


def _restore_view_comments() -> None:
    op.execute(_VIEW_SQL)
    op.execute("""
DO $$
DECLARE r RECORD;
BEGIN
    FOR r IN SELECT col_name, cmt FROM _ts_view_comments WHERE col_name IS NOT NULL LOOP
        EXECUTE format('COMMENT ON COLUMN v_call_log_list.%I IS %L', r.col_name, r.cmt);
    END LOOP;
END $$;
""")
    op.execute(
        "COMMENT ON VIEW v_call_log_list IS "
        "'调用日志列表视图：裁剪展示列；查询条件多时在视图内加表达式索引'"
    )


def _copy_comments(table: str) -> None:
    """新表列注释从旧表复制（LIKE 不继承 COMMENT），满足 test_db_comments 全量强制。"""
    op.execute(f"""
DO $$
DECLARE r RECORD;
BEGIN
    FOR r IN
        SELECT a.attname, col_description(c.oid, a.attnum) AS cmt
        FROM pg_class c
        JOIN pg_attribute a ON a.attrelid = c.oid
        WHERE c.oid = 'model_call_logs'::regclass
          AND a.attnum > 0 AND NOT a.attisdropped
          AND col_description(c.oid, a.attnum) IS NOT NULL
    LOOP
        EXECUTE format('COMMENT ON COLUMN {table}.%I IS %L', r.attname, r.cmt);
    END LOOP;
END $$;
""")
    op.execute(
        "COMMENT ON TABLE " + table + " IS "
        "'模型调用日志（TimescaleDB hypertable，按月自动分块）：写入走批量 sink，查询走 v_call_log_list'"
    )


def upgrade() -> None:
    if not _has_timescale():
        # 测试/本地无扩展：保持原生分区表，整段跳过
        return

    # 1. 建中转表（复制列/默认值/约束/IDENTITY；不复制索引与 COMMENT，下面手动建）
    op.execute(
        "CREATE TABLE model_call_logs_ts "
        "(LIKE model_call_logs INCLUDING DEFAULTS INCLUDING CONSTRAINTS INCLUDING IDENTITY)"
    )

    # 2. 转 hypertable（chunk 1 个月，与原分区粒度对齐）
    op.execute(
        "SELECT create_hypertable('model_call_logs_ts', by_range('created_at', INTERVAL '1 month'))"
    )

    # 3. 搬历史数据（保留原 id；OVERRIDING SYSTEM VALUE 绕过 IDENTITY 自增）
    op.execute(
        f"INSERT INTO model_call_logs_ts ({_COLS}) "
        f"OVERRIDING SYSTEM VALUE SELECT {_COLS} FROM model_call_logs"
    )

    # 4. 主键 + 索引（临时名，避免与旧表在役索引冲突；建在 hypertable 上自动下推各 chunk）
    op.execute(
        "ALTER TABLE model_call_logs_ts "
        "ADD CONSTRAINT model_call_logs_pkey_tsnew PRIMARY KEY (id, created_at)"
    )
    _build_indexes("model_call_logs_ts", "_tsnew")

    # 5. 注释：从旧表复制列注释并覆盖表注释
    _copy_comments("model_call_logs_ts")

    # 6. 原子换名：DROP 依赖视图 -> 旧表改名备份 -> 新表上位 -> 删备份 -> 约束/索引改回正式名 -> 重建视图
    _drop_view_keep_comments()
    op.execute("ALTER TABLE model_call_logs RENAME TO model_call_logs_old")
    op.execute("ALTER TABLE model_call_logs_ts RENAME TO model_call_logs")
    op.execute("DROP TABLE model_call_logs_old")
    op.execute("ALTER INDEX model_call_logs_pkey_tsnew RENAME TO model_call_logs_pkey")
    _rename_indexes("_tsnew")
    _restore_view_comments()

    # 7. 保留策略：drop_chunks（Apache 版可用），180 天与 worker 配置对齐
    op.execute("""
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
        WHERE p.proname = 'add_retention_policy' AND n.nspname = 'public'
    ) THEN
        BEGIN
            PERFORM add_retention_policy('model_call_logs', INTERVAL '180 days', if_not_exists => true);
        EXCEPTION WHEN OTHERS THEN
            RAISE NOTICE 'add_retention_policy 不可用（许可限制），跳过：%', SQLERRM;
        END;
    END IF;
END $$;
""")

    # 8. 压缩策略：仅 TSL 许可可用，Apache 版 RDS 跳过（升级许可后手工放开）
    #    CALL add_columnstore_policy('model_call_logs', after => INTERVAL '30 days');
    #    ALTER TABLE model_call_logs SET (
    #        timescaledb.enable_columnstore = true,
    #        timescaledb.segmentby = 'system_code',
    #        timescaledb.orderby = 'created_at DESC'
    #    );


def downgrade() -> None:
    if not _has_timescale():
        return

    # 反向：新建原生分区表 -> 搬回数据 -> 换名 -> 删 hypertable
    op.execute("""
CREATE TABLE model_call_logs_rg (
    id BIGINT GENERATED ALWAYS AS IDENTITY,
    created_at TIMESTAMPTZ NOT NULL,
    request_id VARCHAR(36) NOT NULL,
    finished_at TIMESTAMPTZ,
    api_key_id CHAR(12), key_prefix VARCHAR(16), alias VARCHAR(64), alias_revision_no INTEGER,
    channel_id CHAR(12), channel_model_id CHAR(12), upstream_model VARCHAR(128), attempts JSONB,
    endpoint VARCHAR(32) NOT NULL, is_stream BOOLEAN NOT NULL, system_code VARCHAR(32), module VARCHAR(64),
    user_login VARCHAR(64), user_name VARCHAR(100), source_missing VARCHAR(16)[], trace_id VARCHAR(64),
    is_retry BOOLEAN, sdk_version VARCHAR(32), client_ip INET, attachments JSONB, ext JSONB,
    status VARCHAR(24) NOT NULL, http_status SMALLINT, error_code VARCHAR(64), error_message VARCHAR(2000),
    reject_layer VARCHAR(16), prompt_tokens BIGINT, completion_tokens BIGINT, cached_tokens BIGINT,
    total_tokens BIGINT, usage_source VARCHAR(16), latency_ms INTEGER, ttft_ms INTEGER,
    price_version_id CHAR(12), input_cost NUMERIC(20,8), output_cost NUMERIC(20,8),
    total_cost NUMERIC(20,8), cost_status VARCHAR(16),
    CONSTRAINT model_call_logs_pkey_rgnew PRIMARY KEY (id, created_at)
) PARTITION BY RANGE (created_at)
""")
    op.execute("CREATE TABLE model_call_logs_rg_default PARTITION OF model_call_logs_rg DEFAULT")
    op.execute(
        f"INSERT INTO model_call_logs_rg ({_COLS}) "
        f"OVERRIDING SYSTEM VALUE SELECT {_COLS} FROM model_call_logs"
    )
    _build_indexes("model_call_logs_rg", "_rgnew")
    _copy_comments("model_call_logs_rg")

    _drop_view_keep_comments()
    op.execute("ALTER TABLE model_call_logs RENAME TO model_call_logs_ts_old")
    op.execute("ALTER TABLE model_call_logs_rg RENAME TO model_call_logs")
    op.execute("DROP TABLE model_call_logs_ts_old")
    op.execute("ALTER INDEX model_call_logs_pkey_rgnew RENAME TO model_call_logs_pkey")
    _rename_indexes("_rgnew")
    _restore_view_comments()
