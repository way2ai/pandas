"""
工作流模块核心业务逻辑层（不依赖 FastAPI HTTP 对象，纯业务规则）
"""

import uuid
from typing import Any

from sqlalchemy import func, select  # func 用于构造 SQL 聚合函数，如 func.count()
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import (
    defer,  # defer 延迟加载指定列：生成 SELECT 时直接跳过该列，PG 不读 TOAST 表！
)

from app.core.response import BusinessError
from app.models.workflow import Workflow
from app.modules.workflow.engine.validator import WorkflowValidateResult, validate_graph
from app.modules.workflow.schemas import (
    WorkflowCreateRequest,
    WorkflowDetail,
    WorkflowListItem,
    WorkflowListResult,
    WorkflowUpdateRequest,
    WorkflowValidateRequest,
)

# 业务常量提取到模块顶部，避免代码里到处写魔法数字 5
MAX_WORKFLOWS_PER_TEAM = 5


def _default_draft_graph() -> dict[str, Any]:
    """
    生成新建工作流时的默认画布草稿：预置 start_1 和 end_1 两个节点，前端打开即可连线。

    返回:
        符合画布 DSL 结构的默认字典
    """
    return {
        "version": "1.0",
        "nodes": [
            {
                "id": "start_1",
                "type": "start",
                "position": {"x": 100, "y": 200},
                "data": {"label": "开始", "config": {"variables": []}},
            },
            {
                "id": "end_1",
                "type": "end",
                "position": {"x": 500, "y": 200},
                "data": {"label": "结束", "config": {"out_text": ""}},
            },
        ],
        "edges": [],
    }


# 下划线开头的函数是 Python 约定，表示“模块内部私有辅助函数”，不对外暴露
async def _get_workflow_or_404(
    db: AsyncSession, team_id: uuid.UUID, workflow_id: uuid.UUID
) -> Workflow:
    """
    统一单条查询 + 防越权（IDOR）守门员：
    同时匹配 id、team_id 和未归档状态，别人即使猜到 UUID 也只能看到 404，不会泄露数据存在性。

    参数:
        db: 异步数据库会话
        team_id: 所属团队 ID
        workflow_id: 目标工作流 UUID

    返回:
        查询到的 Workflow ORM 对象；不存在或无权限时抛出 404 BusinessError
    """
    stmt = select(Workflow).where(
        Workflow.id == workflow_id,
        Workflow.team_id == team_id,
        Workflow.status != "archived",
    )
    result = await db.execute(stmt)
    wf = result.scalar_one_or_none()
    if wf is None:
        raise BusinessError("工作流不存在", code=404)
    return wf


async def create_workflow(
    db: AsyncSession,
    team_id: uuid.UUID,
    owner_id: uuid.UUID,
    body: WorkflowCreateRequest,
) -> WorkflowDetail:
    """
    在指定团队下创建新工作流（受每团队最多 MAX_WORKFLOWS_PER_TEAM 个配额限制）。

    参数:
        db: 异步数据库会话
        team_id: 所属团队 ID
        owner_id: 创建者用户 ID
        body: 创建工作流请求对象（名称与描述）

    返回:
        新创建工作流的 WorkflowDetail 响应模型
    """
    # 1. 统计当前团队未归档的工作流总数：SELECT count(*) FROM workflows WHERE ...
    count_stmt = (
        select(func.count())
        .select_from(Workflow)
        .where(Workflow.team_id == team_id, Workflow.status != "archived")
    )
    # scalar_one() 取出聚合查询的唯一整数结果（如 0, 1, ..., 5）
    used = (await db.execute(count_stmt)).scalar_one()
    if used >= MAX_WORKFLOWS_PER_TEAM:
        raise BusinessError(
            f"每个团队最多创建 {MAX_WORKFLOWS_PER_TEAM} 个工作流", code=400
        )

    # 2. 创建 ORM 对象（db.add 是纯内存操作不 await，commit/refresh 是网络 I/O 必须 await）
    wf = Workflow(
        team_id=team_id,
        owner_id=owner_id,
        name=body.name,
        description=body.description,
        draft_graph=_default_draft_graph(),
    )
    db.add(wf)
    await db.commit()
    await db.refresh(wf)

    # model_validate(wf) 利用 from_attributes=True 将 ORM 对象转为 Pydantic 响应模型
    return WorkflowDetail.model_validate(wf)


async def list_workflows(db: AsyncSession, team_id: uuid.UUID) -> WorkflowListResult:
    """
    查询指定团队下所有未归档的工作流列表（延迟加载 draft_graph 以优化性能），按更新时间倒序返回。

    参数:
        db: 异步数据库会话
        team_id: 所属团队 ID

    返回:
        包含列表项、已用数量和配额上限的 WorkflowListResult 对象
    """
    # 关键性能点：.options(defer(Workflow.draft_graph)) 让 SQL 不查 draft_graph 大字段！
    stmt = (
        select(Workflow)
        .options(defer(Workflow.draft_graph))
        .where(Workflow.team_id == team_id, Workflow.status != "archived")
        .order_by(Workflow.updated_at.desc())  # 按最近更新时间倒序排列
    )
    result = await db.execute(stmt)
    # .scalars().all() 把 SQLAlchemy 返回的每行单元素元组解包成 list[Workflow]
    workflows = result.scalars().all()

    # Python 列表推导式：把每个 ORM 对象转成 WorkflowListItem
    items = [WorkflowListItem.model_validate(wf) for wf in workflows]
    return WorkflowListResult(
        items=items, used=len(items), limit=MAX_WORKFLOWS_PER_TEAM
    )


async def get_workflow(
    db: AsyncSession, team_id: uuid.UUID, workflow_id: uuid.UUID
) -> WorkflowDetail:
    """
    查询单个工作流的完整详情（包含画布草稿 draft_graph）。

    参数:
        db: 异步数据库会话
        team_id: 所属团队 ID
        workflow_id: 目标工作流 UUID

    返回:
        工作流详情 WorkflowDetail 对象
    """
    wf = await _get_workflow_or_404(db, team_id, workflow_id)
    return WorkflowDetail.model_validate(wf)


async def update_workflow(
    db: AsyncSession,
    team_id: uuid.UUID,
    workflow_id: uuid.UUID,
    body: WorkflowUpdateRequest,
) -> WorkflowDetail:
    """
    按需更新指定工作流的名称、描述或画布草稿（仅覆盖非 None 字段）。

    参数:
        db: 异步数据库会话
        team_id: 所属团队 ID
        workflow_id: 目标工作流 UUID
        body: 更新工作流请求对象

    返回:
        更新后的工作流详情 WorkflowDetail 对象
    """
    wf = await _get_workflow_or_404(db, team_id, workflow_id)
    if body.name is not None:
        wf.name = body.name
    if body.description is not None:
        wf.description = body.description
    if body.draft_graph is not None:
        wf.draft_graph = body.draft_graph
    await db.commit()
    await db.refresh(wf)
    return WorkflowDetail.model_validate(wf)


async def delete_workflow(
    db: AsyncSession,
    team_id: uuid.UUID,
    workflow_id: uuid.UUID,
) -> None:
    """
    软删除指定工作流：将其状态标记为 archived，保留历史记录并释放团队配额。

    参数:
        db: 异步数据库会话
        team_id: 所属团队 ID
        workflow_id: 目标工作流 UUID

    返回:
        None
    """
    wf = await _get_workflow_or_404(db, team_id, workflow_id)
    # 软删除：改状态为 archived，既保留历史运行记录可追溯，又自动释放 5 个配额
    wf.status = "archived"
    await db.commit()


async def validate_workflow(
    db: AsyncSession,
    team_id: uuid.UUID,
    workflow_id: uuid.UUID,
    body: WorkflowValidateRequest | None = None,
) -> WorkflowValidateResult:
    """
    校验指定工作流的 Graph DSL

    参数:
        db: 异步数据库会话
        team_id: 当前团队 ID
        workflow_id: 工作流 ID
        body: 可选请求体；若传入 draft_graph 则优先校验它，否则校验库里的草稿

    返回:
        WorkflowValidateResult（含 valid 布尔值与精确到 node_id 的错误列表）
    """
    wf = await _get_workflow_or_404(db, team_id, workflow_id)

    target_graph = (
        body.draft_graph
        if body is not None and body.draft_graph is not None
        else wf.draft_graph
    )

    return validate_graph(target_graph)
