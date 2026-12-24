"""
工作流模块核心业务逻辑层（不依赖 FastAPI HTTP 对象，纯业务规则）
"""

import asyncio
import datetime
import uuid
from typing import Any

from sqlalchemy import (  # func 用于构造 SQL 聚合函数，如 func.count()
    func,
    select,
    tuple_,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import (
    defer,  # defer 延迟加载指定列：生成 SELECT 时直接跳过该列，PG 不读 TOAST 表！
)

from app.core.response import BusinessError
from app.extensions.database import AsyncSessionLocal
from app.extensions.storage import trace_storage
from app.models.workflow import Workflow, WorkflowRun
from app.modules.workflow.engine.validator import (
    GraphDSL,
    WorkflowValidateResult,
    validate_graph,
)
from app.modules.workflow.schemas import (
    WorkflowCreateRequest,
    WorkflowDetail,
    WorkflowListItem,
    WorkflowListResult,
    WorkflowUpdateRequest,
    WorkflowValidateRequest,
)

from .schemas import WorkflowRunListItem, WorkflowRunListResult, WorkflowRunRequest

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
                "label": "开始",
                "type": "start",
                "position": {"x": 100, "y": 200},
                "data": {"config": {"variables": []}},
            },
            {
                "id": "end_1",
                "label": "结束",
                "type": "end",
                "position": {"x": 500, "y": 200},
                "data": {"config": {"out_text": ""}},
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


async def prepare_workflow_run(
    team_id: uuid.UUID,
    workflow_id: uuid.UUID,
    body: WorkflowRunRequest,
) -> GraphDSL:
    """
    运行前置校验：防越权查出工作流 -> 静态校验 DSL -> 返回可编译的 GraphDSL。
    校验不通过直接抛 BusinessError(400)，不会创建无效的运行记录。
    """
    async with AsyncSessionLocal() as db:
        wf = await _get_workflow_or_404(db, team_id, workflow_id)
        target_graph = (
            body.draft_graph if body.draft_graph is not None else wf.draft_graph
        )

        validation = validate_graph(target_graph)
        if not validation.valid:
            first_msg = (
                validation.errors[0].message
                if validation.errors
                else "工作流配置不合法"
            )
            raise BusinessError(f"工作流校验失败: {first_msg}", code=400)

        return GraphDSL.model_validate(target_graph)


async def list_workflow_runs(
    db: AsyncSession,
    team_id: uuid.UUID,
    workflow_id: uuid.UUID,
    *,
    cursor: str | None = None,
    limit: int = 10,
    status: str | None = None,
    session_id: str | None = None,
) -> WorkflowRunListResult:
    """
    游标分页查询工作流运行历史（强制上限 max_limit=20，且 defer 跳过大 JSONB 字段）。
    """
    # 先校验工作流归属，防止越权查别人工作流的历史
    await _get_workflow_or_404(db, team_id, workflow_id)

    # 硬限制每页最多 20 条
    page_size = max(1, min(limit, 20))

    stmt = (
        select(WorkflowRun)
        # 延迟加载大字段，SQL 不查 inputs / outputs / interrupt_payload！
        .options(
            defer(WorkflowRun.inputs),
            defer(WorkflowRun.outputs),
            defer(WorkflowRun.interrupt_payload),
        )
        .where(
            WorkflowRun.team_id == team_id,
            WorkflowRun.workflow_id == workflow_id,
        )
    )

    if status:
        stmt = stmt.where(WorkflowRun.status == status)
    if session_id:
        stmt = stmt.where(WorkflowRun.session_id == session_id)

    # 解析游标 "2026-12-19T10:00:00+00:00|uuid" 并用 SQL 元组比较精确翻页
    if cursor:
        try:
            ts_str, id_str = cursor.split("|", 1)
            cursor_ts = datetime.datetime.fromisoformat(ts_str)
            cursor_id = uuid.UUID(id_str)
        except ValueError as exc:
            raise BusinessError("无效的分页游标 cursor", code=400) from exc
        stmt = stmt.where(
            tuple_(WorkflowRun.created_at, WorkflowRun.id) < (cursor_ts, cursor_id)
        )

    # 多查 1 条（page_size + 1），用来 O(1) 判断是否还有下一页
    stmt = stmt.order_by(WorkflowRun.created_at.desc(), WorkflowRun.id.desc()).limit(
        page_size + 1
    )

    rows = list((await db.execute(stmt)).scalars().all())
    has_more = len(rows) > page_size
    page_rows = rows[:page_size]

    next_cursor = None
    if has_more and page_rows:
        last = page_rows[-1]
        next_cursor = f"{last.created_at.isoformat()}|{last.id}"

    return WorkflowRunListResult(
        items=[WorkflowRunListItem.model_validate(r) for r in page_rows],
        next_cursor=next_cursor,
        has_more=has_more,
    )


async def get_workflow_run_trace(
    db: AsyncSession,
    team_id: uuid.UUID,
    workflow_id: uuid.UUID,
    run_id: uuid.UUID,
) -> dict[str, Any]:
    """
    按 run_id 按需拉取该次运行的节点明细轨迹 JSON（同时校验 team_id + workflow_id + run_id 防 IDOR 越权）。

    参数:
        db: 异步数据库会话
        team_id: 当前团队 ID
        workflow_id: 工作流 ID
        run_id: 运行记录 ID

    返回:
        追踪信息字典，包含节点执行状态、日志等；若尚未落盘 Trace，返回空轨迹而不是报错
    """
    stmt = select(WorkflowRun).where(
        WorkflowRun.id == run_id,
        WorkflowRun.workflow_id == workflow_id,
        WorkflowRun.team_id == team_id,
    )
    run = (await db.execute(stmt)).scalar_one_or_none()
    if run is None:
        raise BusinessError("运行记录不存在", code=404)

    # 若尚未落盘 Trace，返回空轨迹而不是报错
    if not run.trace_object_key:
        return {"run_id": str(run.id), "events": []}

    # 用线程池读取本地磁盘 JSON，避免阻塞事件循环
    trace = await asyncio.to_thread(trace_storage.load_json, run.trace_object_key)
    return trace or {"run_id": str(run.id), "events": []}
