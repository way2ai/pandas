"""
工作流模块 Pydantic 请求/响应模型（DTO）
"""

import datetime
import uuid
from typing import Any

from pydantic import (  # Field 用于声明字段长度/范围约束和默认值
    BaseModel,
    ConfigDict,
    Field,
)


class WorkflowCreateRequest(BaseModel):
    # 配置 Pydantic 模型，自动去掉字符串首尾空格
    model_config = ConfigDict(str_strip_whitespace=True)

    # ...（省略号）在 Pydantic Field 里表示“必填字段”
    name: str = Field(..., min_length=1, max_length=100)
    # str | None = None 表示可选字段，前端不传时默认 None
    description: str | None = Field(default=None, max_length=500)


class WorkflowListItem(BaseModel):
    # 关键配置！默认 Pydantic 只接受 dict，开了 from_attributes=True 后才能直接接收 ORM 对象
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    description: str | None
    status: str
    published_version_id: uuid.UUID | None
    created_at: datetime.datetime
    updated_at: datetime.datetime
    # 注意：列表模型故意不包含 draft_graph，防止误把大 JSONB 序列化给前端！


# Python 类继承：WorkflowDetail 自动拥有 WorkflowListItem 的所有字段和 model_config，只增量补充 draft_graph
class WorkflowDetail(WorkflowListItem):
    draft_graph: dict[str, Any]


class WorkflowUpdateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    draft_graph: dict[str, Any] | None = Field(default=None)


class WorkflowListResult(BaseModel):
    items: list[WorkflowListItem]
    used: int
    limit: int


class WorkflowValidateRequest(BaseModel):
    draft_graph: dict[str, Any] | None = None
