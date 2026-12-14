"""Alembic env：复用 lunz.db 标准实现。命令行使用时 URL 取 AIGW_DATABASE__DSN 或配置。"""

from __future__ import annotations

import os

from alembic import context
from lunz.db.migrate import env_main

_dsn = os.environ.get("AIGW_DATABASE__DSN") or os.environ.get("DATABASE_DSN")
if _dsn and not context.config.get_main_option("sqlalchemy.url"):
    if _dsn.startswith("postgresql://"):
        _dsn = "postgresql+psycopg://" + _dsn[len("postgresql://") :]
    context.config.set_main_option("sqlalchemy.url", _dsn)

env_main()
