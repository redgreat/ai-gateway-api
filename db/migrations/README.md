# 数据库迁移（Alembic）

- 布局：`alembic.ini`、`env.py`（复用 `lunz.db` 标准配置）、`versions/`。
- 命名：`alembic revision --rev-id 0001 -m "identity_and_common"`；`rev-id` 四位递增，禁止改已发布文件。
- 写法：`op.execute()` 原生 SQL；每列中文 `COMMENT`；遵守 `docs/PostgreSQL数据库规范.md` §7。
- 执行：应用启动时自动 `upgrade heads`（advisory lock、lock_timeout、失败退出）；本地可手工 `uv run alembic upgrade heads`。
- procrastinate 的 schema 在其独立分支随 `heads` 一起迁移，不手工执行其 SQL。
