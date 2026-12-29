"""
工作流模块 Pydantic 请求/响应模型（DTO）
"""

import datetime
import uuid
from decimal import Decimal
from typing import Any, Literal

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
    # 画布草稿乐观锁版本号（从 1 开始递增），前端保存时回传 expected_version 做 CAS 校验
    draft_version: int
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
    # 乐观锁期望版本号（ge=1 校验必须为正整数）：
    # - 传入时：后端执行原子 CAS 校验（WHERE draft_version = expected_version），不匹配则拒绝并返回 409；
    # - 省略（None）时：用于冲突弹窗“强制覆盖”或仅改名称等非画布场景，但仍会将 draft_version 原子 +1
    expected_version: int | None = Field(default=None, ge=1)


class WorkflowListResult(BaseModel):
    items: list[WorkflowListItem]
    used: int
    limit: int


class WorkflowValidateRequest(BaseModel):
    draft_graph: dict[str, Any] | None = None


class WorkflowRunRequest(BaseModel):
    # Phase 1 默认 debug 调试草稿（Phase 2 再开放 published）
    mode: Literal["debug", "published"] = "debug"
    # 对外响应模式（参考 Dify / Coze 设计，底层完全复用同一套 runner.py）：
    # - streaming（默认）：SSE 实时流式推送（适合对话机器人、打字机效果）
    # - blocking：非流式同步等待，直接返回最终 JSON（适合 <60s~120s 的后端脚本/API 集成）
    # - async：投递 RabbitMQ 持久化队列立刻返回 run_id，通过轮询或 Webhook 获取结果（适合长耗时任务）
    response_mode: Literal["streaming", "blocking", "async"] = "streaming"
    # 传给 start 节点的初始入参
    inputs: dict[str, Any] = Field(default_factory=dict)
    # 可选对话分组 ID（未传时由系统自动生成 UUID7，用于多轮对话归组与会话变量持久化）
    conversation_id: str | None = Field(default=None, max_length=100)
    # 可选：本次触发时传入/覆盖的会话变量（例如第三方用户 ID、外部上下文），会话期间持久化生效
    conversation_variables: dict[str, Any] = Field(default_factory=dict)
    # 可选幂等键（也可通过 HTTP Header `Idempotency-Key` 传入）：24h 内相同键防重复触发
    idempotency_key: str | None = Field(default=None, max_length=128)
    # 可选：blocking 模式下单次同步等待超时上限（秒，范围 5~120，默认取系统上限 120s）
    timeout_seconds: int | None = Field(default=None, ge=5, le=120)
    # 可选：async 模式下任务到达终态/挂起态后的 Webhook 回调地址（仅支持 http/https）
    callback_url: str | None = Field(default=None, max_length=1000)
    # 可选：async 模式下用于生成回调签名 Header `X-Way2ai-Signature` 的密钥
    callback_secret: str | None = Field(default=None, max_length=256)
    # 可选：前端调试时可直接传当前未保存的画布草稿
    draft_graph: dict[str, Any] | None = None


class WorkflowRunListItem(BaseModel):
    # from_attributes=True 允许直接从 SQLAlchemy ORM 对象 WorkflowRun 转换
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workflow_id: uuid.UUID
    trigger_type: str
    conversation_id: str | None
    status: str
    total_steps: int
    total_tokens_in: int
    total_tokens_out: int
    total_cost_usd: Decimal
    duration_ms: int | None
    error_message: str | None
    feedback: str | None = None
    feedback_comment: str | None = None
    started_at: datetime.datetime
    finished_at: datetime.datetime | None
    created_at: datetime.datetime
    # 注意：故意不包含 inputs / outputs 大 JSONB，防止列表接口 OOM！


class WorkflowRunListResult(BaseModel):
    items: list[WorkflowRunListItem]
    # 下一页游标（格式："ISO时间|UUID"），没有下一页时为 None
    next_cursor: str | None = None
    has_more: bool = False


class WorkflowRunDetail(WorkflowRunListItem):
    """
    单次工作流运行详情响应模型（供 GET /workflows/{id}/runs/{run_id} 轮询使用）。
    继承 WorkflowRunListItem 的全部统计字段，仅在单行主键查询时按需携带 inputs / outputs / interrupt_payload。
    """

    inputs: dict[str, Any] | None = None
    outputs: dict[str, Any] | None = None
    interrupt_payload: dict[str, Any] | None = None


class WorkflowResumeRequest(BaseModel):
    """人工介入审批恢复请求体（POST /workflows/{id}/runs/{run_id}/resume）"""

    approved: bool = True
    comment: str = Field(default="", max_length=2000)
    form_data: dict[str, Any] = Field(default_factory=dict)
    # 调试模式下可选传入当前画布草稿（未传则默认使用库中草稿）
    draft_graph: dict[str, Any] | None = None


class WorkflowRetryRequest(BaseModel):
    """从失败节点断点续跑请求体（POST /workflows/{id}/runs/{run_id}/retry）"""

    draft_graph: dict[str, Any] | None = None


class WorkflowPublishRequest(BaseModel):
    """发布不可变版本请求体（POST /workflows/{id}/publish）"""

    changelog: str | None = Field(default=None, max_length=1000)


class WorkflowVersionInfo(BaseModel):
    """发布版本响应模型"""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workflow_id: uuid.UUID
    version: int
    changelog: str | None
    created_by: uuid.UUID
    created_at: datetime.datetime


class WorkflowRunFeedbackRequest(BaseModel):
    """用户满意度反馈请求体（POST /workflows/{id}/runs/{run_id}/feedback）"""

    feedback: Literal["like", "dislike"]
    comment: str | None = Field(default=None, max_length=1000)


class WorkflowMetricsResult(BaseModel):
    """5 大监控指标聚合结果（全量 SQL 聚合，绝不拉进 Python 内存算）"""

    total_runs: int
    total_sessions: int
    active_users: int
    avg_turns_per_session: float
    avg_duration_ms: float
    like_count: int
    dislike_count: int
    like_rate: float
    dislike_rate: float
    total_tokens_in: int
    total_tokens_out: int
    total_cost_usd: Decimal


class WorkflowTriggerCreateRequest(BaseModel):
    """创建外部触发器请求体（Phase 3：Webhook / Cron / Email / API Key）"""

    trigger_type: Literal["webhook", "cron", "email", "api_key"] = "webhook"
    enabled: bool = True
    config: dict[str, Any] = Field(default_factory=dict)


class WorkflowTriggerItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workflow_id: uuid.UUID
    trigger_type: str
    enabled: bool
    config: dict[str, Any]
    created_at: datetime.datetime
    updated_at: datetime.datetime


class WorkflowTriggerCreatedResult(WorkflowTriggerItem):
    # 仅创建 Webhook 时明文返回一次密钥，数据库里只存 SHA-256 哈希！
    webhook_secret: str | None = None
    webhook_url: str | None = None


class WorkflowTriggerUpdateRequest(BaseModel):
    """更新触发器启用状态请求体（PATCH /workflows/{id}/triggers/{trigger_id}）"""

    enabled: bool
