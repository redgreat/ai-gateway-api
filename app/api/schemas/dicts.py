"""数据字典响应模型。"""

from __future__ import annotations

from datetime import datetime

from app.api.schemas.common import ApiModel


class DictType(ApiModel):
    """字典类型。"""

    id: str
    type_code: str
    type_name: str
    is_system: bool
    status: str
    remark: str | None = None
    version: int
    created_at: datetime
    updated_at: datetime


class DictTypeListItem(DictType):
    """字典类型列表行（含字典项数）。"""

    item_count: int


class DictItem(ApiModel):
    """字典项。"""

    id: str
    type_code: str
    item_value: str
    item_label: str
    sort: int
    status: str
    remark: str | None = None
    version: int
    created_at: datetime
    updated_at: datetime


class DictOption(ApiModel):
    """启用字典项（下拉数据源，fn_getitemsbytype）。"""

    item_value: str
    item_label: str
    sort: int
