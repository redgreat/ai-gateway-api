"""Add system module display names."""

from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE system_modules ADD COLUMN display_name VARCHAR(64)")
    op.execute("COMMENT ON COLUMN system_modules.display_name IS '模块显示别名'")


def downgrade() -> None:
    op.execute("ALTER TABLE system_modules DROP COLUMN display_name")
