"""响应模型公共件：基类、分页封套、items 封套、懒查总数。"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class ApiModel(BaseModel):
    """响应模型基类：只声明对外契约字段，未声明字段（密文、哈希等）序列化时被过滤。"""

    model_config = ConfigDict(from_attributes=True)


class Page[T](ApiModel):
    """offset 分页列表封套。总数不随列表返回，走 /count 懒查。"""

    page: int
    size: int
    items: list[T]


class Items[T](ApiModel):
    """不分页的列表封套。"""

    items: list[T]


class Count(ApiModel):
    """懒查总数。"""

    total: int
