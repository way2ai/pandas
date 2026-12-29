"""
工作流模块 ORM 模型
包含：Workflow, WorkflowVersion, WorkflowRun, WorkflowTrigger

设计规范：
1. 采用逻辑外键（不建物理 ForeignKey，保留普通索引 index=True），由应用层校验关联，避免高并发锁争用和分库/分区障碍
2. 强防重字段（如版本号）保留 UniqueConstraint（PG 底层自动建唯一索引），防止并发写脏数据
"""

import datetime  # 标准库：处理时间与时区（datetime.UTC）
import uuid  # 标准库：UUID 类型，对应 PostgreSQL 原生 uuid 列
from decimal import Decimal  # 精确十进制数，用于费用计算，避免 float 二进制精度误差
from typing import (
    Any,  # 大写 Any 是类型注解（注意不是内置函数小写 any），表示任意 JSON 值
)

from sqlalchemy import (
    Boolean,  # 布尔类型列
    DateTime,  # 时间戳列
    Index,  # 复合/联合索引（声明在 __table_args__ 中）
    Integer,  # 整型列
    Numeric,  # 定点数列，如 Numeric(12, 6) 对应 Decimal
    String,  # 变长字符串列（VARCHAR）
    Text,  # 不限长度的长文本列（适合错误信息、备注、变更日志）
    UniqueConstraint,  # 联合唯一约束（PG 底层会自动创建唯一索引）
)
from sqlalchemy.dialects.postgresql import (
    JSONB,  # PG 专属二进制 JSONB，性能优于普通 JSON
)
from sqlalchemy.orm import Mapped, mapped_column  # SQLAlchemy 2.0 强类型列声明语法

from .base import Base, CreatedAtMixin, DescriptionMixin, IdMixin, UpdatedAtMixin


# Mixin 多继承：按从左到右组合公共字段；Base 必须放最后（符合 Python MRO 规则）
class Workflow(IdMixin, DescriptionMixin, CreatedAtMixin, UpdatedAtMixin, Base):
    """工作流主表：存元信息与当前画布草稿"""

    __tablename__ = "workflows"

    # 逻辑外键：所属工作空间 ID（最左前缀已被联合索引 ix_workflows_ws_id 覆盖，不建冗余单列索引）
    workspace_id: Mapped[uuid.UUID] = mapped_column()

    # 逻辑外键：创建人 ID（对应 users.id），不加物理 ForeignKey
    owner_id: Mapped[uuid.UUID] = mapped_column(index=True)

    # 工作流名称，最长 100 字符
    name: Mapped[str] = mapped_column(String(100))

    # 状态枚举：draft（草稿）/ published（已发布）/ archived（已归档软删除）
    status: Mapped[str] = mapped_column(String(20), default="draft")

    # 画布草稿 DSL JSON；注意 default=dict 传构造函数本身（不加括号），避免可变默认对象共享坑
    draft_graph: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)

    # 画布草稿乐观锁版本号（每次更新草稿/元信息时原子 +1，防多人或双窗口后写覆盖前写）
    # 同时声明 default=1（Python ORM 层默认值）和 server_default="1"（PostgreSQL DDL 层 DEFAULT 1），
    # 保证无论是 ORM 新建还是存量表 ALTER TABLE 补列，版本号都不会出现 NULL
    draft_version: Mapped[int] = mapped_column(
        Integer, default=1, server_default="1", nullable=False
    )

    # 当前线上生效的发布版本 ID（未发布时为 None）；uuid.UUID | None 表示数据库可为 NULL
    published_version_id: Mapped[uuid.UUID | None] = mapped_column(default=None)

    __table_args__ = (
        # 联合索引（最左前缀原则）：
        # 1. 加速按空间查列表与配额统计 WHERE workspace_id = ?
        # 2. UUIDv7 按时间有序，WHERE workspace_id = ? ORDER BY id DESC 可直接走索引免排序
        Index("ix_workflows_ws_id", "workspace_id", "id"),
    )


# 版本快照是不可变记录，只需要 id + created_at，不需要 UpdatedAtMixin 和 DescriptionMixin
class WorkflowVersion(IdMixin, CreatedAtMixin, Base):
    """工作流发布版本快照表（不可变）"""

    __tablename__ = "workflow_versions"

    # 逻辑外键：所属工作空间 ID（为未来按 workspace_id 水平分片保留一致租户键）
    workspace_id: Mapped[uuid.UUID] = mapped_column()

    # 逻辑外键：所属工作流 ID
    workflow_id: Mapped[uuid.UUID] = mapped_column(index=True)

    # 递增版本号（1, 2, 3...）
    version: Mapped[int] = mapped_column(Integer)

    # 发布时刻冻结的完整 DSL 快照，线上触发只读这份快照，不受后续编辑草稿影响
    graph_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)

    # 发布变更说明，允许为空，用 Text 避免长度截断
    changelog: Mapped[str | None] = mapped_column(Text, default=None)

    # 逻辑外键：发布人 ID（对应 users.id）
    created_by: Mapped[uuid.UUID] = mapped_column()

    __table_args__ = (
        # 唯一约束兜底：防止两个并发发布请求同时生成重复的 (workflow_id, version)
        UniqueConstraint("workflow_id", "version", name="uix_workflow_version"),
        Index("ix_workflow_versions_ws_wf", "workspace_id", "workflow_id"),
    )


class WorkflowRun(IdMixin, CreatedAtMixin, UpdatedAtMixin, Base):
    """工作流运行实例表：1 次运行 = 1 行，同时支撑会话历史与 5 大监控指标"""

    __tablename__ = "workflow_runs"

    # ---- 身份与关联（id 继承自 IdMixin，直接作为 LangGraph 的 thread_id）----
    # 最左前缀已被 ix_workflow_runs_ws_wf_created 覆盖，去掉冗余单列 index=True
    workspace_id: Mapped[uuid.UUID] = mapped_column()
    workflow_id: Mapped[uuid.UUID] = mapped_column(index=True)
    # 调试运行草稿时为 None，运行已发布版本时填对应 workflow_versions.id
    version_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    # 触发来源：debug / web / api / webhook / cron / email
    trigger_type: Mapped[str] = mapped_column(String(20), default="debug")

    # ---- 会话与统计维度 ----
    # 终端触发用户标识（用于监控大盘按天去重统计“活跃用户数”）
    end_user_id: Mapped[str | None] = mapped_column(
        String(100), index=True, default=None
    )
    # 多轮对话分组 ID（用于单对话游标分页和计算“平均对话次数”）
    conversation_id: Mapped[str | None] = mapped_column(String(100), default=None)
    # 用户满意度反馈：like / dislike / None
    feedback: Mapped[str | None] = mapped_column(String(20), default=None)
    feedback_comment: Mapped[str | None] = mapped_column(Text, default=None)

    # ---- 执行状态与数据 ----
    # queued / running / waiting_human / succeeded / failed / cancelled / expired
    status: Mapped[str] = mapped_column(String(20), default="running", index=True)
    inputs: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    outputs: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    # Phase 2 人工介入挂起时，保存前端审批表单所需的上下文数据
    interrupt_payload: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB, default=None
    )
    # 错误信息用 Text（代码写入前按 4KB 截断），避免 String(255) 写入报错截断异常
    error_message: Mapped[str | None] = mapped_column(Text, default=None)

    # 节点级运行明细不存 PG（避免 216k 行/天膨胀），写入 Elasticsearch 8，这里只存定位键 "{index_name}/{run_id}"
    trace_object_key: Mapped[str | None] = mapped_column(String(255), default=None)

    # ---- 性能与计费（运行结束时快照落库）----
    total_steps: Mapped[int] = mapped_column(Integer, default=0)
    total_tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    total_tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    # Numeric(12, 6) = 总计 12 位、小数点后 6 位；Decimal("0") 必须传字符串防浮点误差
    total_cost_usd: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), default=Decimal(0)
    )
    # 总耗时（毫秒）；运行未结束时为 None，区分“尚未完成”与“耗时 0ms”
    duration_ms: Mapped[int | None] = mapped_column(Integer, default=None)

    # 开始时间：创建记录时默认取当前 UTC 时间（lambda 保证每次新建行都动态取值）
    started_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.datetime.now(datetime.UTC),
    )
    # 结束时间：运行中必须为 None，等进入终态（succeeded/failed/cancelled）时再回写
    finished_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )

    __table_args__ = (
        # 联合索引（最左前缀原则）：加速按空间 + 工作流查“今日/近7日/近30日”历史与监控聚合
        Index(
            "ix_workflow_runs_ws_wf_created", "workspace_id", "workflow_id", "created_at"
        ),
        # 联合索引：加速单对话游标分页 WHERE conversation_id = ? AND (created_at, id) < (?, ?)
        Index(
            "ix_workflow_runs_conversation_cursor",
            "conversation_id",
            "created_at",
            "id",
        ),
    )


class WorkflowTrigger(IdMixin, CreatedAtMixin, UpdatedAtMixin, Base):
    """外部触发器配置表（Phase 3 启用：Webhook / Cron / Email / Open API）"""

    __tablename__ = "workflow_triggers"

    # 逻辑外键：所属工作空间 ID
    workspace_id: Mapped[uuid.UUID] = mapped_column()

    # 逻辑外键：关联工作流 ID
    workflow_id: Mapped[uuid.UUID] = mapped_column(index=True)

    # 触发器类型：webhook / cron / email / api_key
    trigger_type: Mapped[str] = mapped_column(String(20))

    # 开关：是否启用该触发器
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)

    # 触发器专属配置（如 Cron 表达式、Webhook Secret 哈希、邮箱匹配规则、默认 callback_url）
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)

    __table_args__ = (
        Index("ix_workflow_triggers_ws_wf", "workspace_id", "workflow_id"),
    )
