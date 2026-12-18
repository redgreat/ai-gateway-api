"""0022 附件类型白名单扩充（PDF / Office / CSV 等文档类）

Revision ID: 0022

背景：个人调用（WorkBuddy 等）带 PDF / Excel 等文档附件时，网关需接收、原样透传上游
并归档 OSS，日志记录 OSS 地址供调用日志列表与详情下载。原白名单仅 image/ 与 audio/。

变更：
1. sys_settings.invoke.attachment_allowed_prefixes 默认值扩充文档类型前缀
2. model_call_logs.attachments 列备注补充元数据字段（含 oss_key / oss_url）
"""

import json

from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None

_ALLOWED_PREFIXES = [
    "image/",
    "audio/",
    "application/pdf",
    "text/csv",
    "text/plain",
    "application/msword",
    "application/vnd.ms-excel",
    "application/vnd.ms-powerpoint",
    "application/vnd.openxmlformats-officedocument.",
]


def upgrade() -> None:
    value = json.dumps(_ALLOWED_PREFIXES, ensure_ascii=False)
    op.execute(
        f"""
UPDATE sys_settings
SET setting_value = '{value}'::jsonb,
    remark = '附件类型白名单（前缀匹配；含图片/音频/PDF/Office/CSV 等文档）'
WHERE setting_key = 'invoke.attachment_allowed_prefixes' AND deleted IS FALSE
"""
    )
    op.execute(
        "COMMENT ON COLUMN model_call_logs.attachments IS "
        "'附件元数据 JSON（name/content_type/size_bytes/sha256/oss_key/oss_url；不落内容与签名 URL）'"
    )


def downgrade() -> None:
    op.execute(
        """
UPDATE sys_settings
SET setting_value = '["image/", "audio/"]'::jsonb,
    remark = '多模态附件类型白名单（前缀匹配）'
WHERE setting_key = 'invoke.attachment_allowed_prefixes' AND deleted IS FALSE
"""
    )
    op.execute("COMMENT ON COLUMN model_call_logs.attachments IS '附件元数据 JSON（不落内容）'")
