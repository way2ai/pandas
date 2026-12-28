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
from app.models.base import generate_uuid7
from app.models.workflow import Workflow, WorkflowRun, WorkflowVersion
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

from .schemas import (
    WorkflowPublishRequest,
    WorkflowRunListItem,
    WorkflowRunListResult,
    WorkflowRunRequest,
    WorkflowVersionInfo,
)

# 业务常量提取到模块顶部，避免代码里到处写魔法数字 5
MAX_WORKFLOWS_PER_WORKSPACE = 5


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
    db: AsyncSession, workspace_id: uuid.UUID, workflow_id: uuid.UUID
) -> Workflow:
    """
    防线 3（Service 层双条件查询 + 防 IDOR 越权守门员）：
    同时匹配 id、workspace_id 和未归档状态，别人即使猜到 UUID 也只能看到 404，不会泄露数据存在性。

    参数:
        db: 异步数据库会话
        workspace_id: 所属工作空间 ID
        workflow_id: 目标工作流 UUID

    返回:
        查询到的 Workflow ORM 对象；不存在或无权限时抛出 404 BusinessError
    """
    stmt = select(Workflow).where(
        Workflow.id == workflow_id,
        Workflow.workspace_id == workspace_id,
        Workflow.status != "archived",
    )
    result = await db.execute(stmt)
    wf = result.scalar_one_or_none()
    if wf is None:
        raise BusinessError("工作流不存在", code=404)
    return wf


async def create_workflow(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    owner_id: uuid.UUID,
    body: WorkflowCreateRequest,
) -> WorkflowDetail:
    """
    在指定工作空间下创建新工作流（受每空间最多 MAX_WORKFLOWS_PER_WORKSPACE 个配额限制）。

    参数:
        db: 异步数据库会话
        workspace_id: 所属工作空间 ID
        owner_id: 创建者用户 ID
        body: 创建工作流请求对象（名称与描述）

    返回:
        新创建工作流的 WorkflowDetail 响应模型
    """
    # 1. 统计当前工作空间未归档的工作流总数（命中联合索引 ix_workflows_ws_id 最左前缀）
    count_stmt = (
        select(func.count())
        .select_from(Workflow)
        .where(Workflow.workspace_id == workspace_id, Workflow.status != "archived")
    )
    used = (await db.execute(count_stmt)).scalar_one()
    if used >= MAX_WORKFLOWS_PER_WORKSPACE:
        raise BusinessError(
            f"每个工作空间最多创建 {MAX_WORKFLOWS_PER_WORKSPACE} 个工作流", code=400
        )

    # 2. 创建 ORM 对象（db.add 是纯内存操作不 await，commit/refresh 是网络 I/O 必须 await）
    wf = Workflow(
        workspace_id=workspace_id,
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


async def list_workflows(
    db: AsyncSession, workspace_id: uuid.UUID
) -> WorkflowListResult:
    """
    查询指定工作空间下所有未归档的工作流列表（延迟加载 draft_graph 以优化性能），按更新时间倒序返回。

    参数:
        db: 异步数据库会话
        workspace_id: 所属工作空间 ID

    返回:
        包含列表项、已用数量和配额上限的 WorkflowListResult 对象
    """
    stmt = (
        select(Workflow)
        .options(defer(Workflow.draft_graph))
        .where(Workflow.workspace_id == workspace_id, Workflow.status != "archived")
        .order_by(Workflow.updated_at.desc())
    )
    result = await db.execute(stmt)
    workflows = result.scalars().all()

    items = [WorkflowListItem.model_validate(wf) for wf in workflows]
    return WorkflowListResult(
        items=items, used=len(items), limit=MAX_WORKFLOWS_PER_WORKSPACE
    )


async def get_workflow(
    db: AsyncSession, workspace_id: uuid.UUID, workflow_id: uuid.UUID
) -> WorkflowDetail:
    """
    查询单个工作流的完整详情（包含画布草稿 draft_graph）。

    参数:
        db: 异步数据库会话
        workspace_id: 所属工作空间 ID
        workflow_id: 目标工作流 UUID

    返回:
        工作流详情 WorkflowDetail 对象
    """
    wf = await _get_workflow_or_404(db, workspace_id, workflow_id)
    return WorkflowDetail.model_validate(wf)


async def update_workflow(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    workflow_id: uuid.UUID,
    body: WorkflowUpdateRequest,
) -> WorkflowDetail:
    """
    按需更新指定工作流的名称、描述或画布草稿（仅覆盖非 None 字段）。

    参数:
        db: 异步数据库会话
        workspace_id: 所属工作空间 ID
        workflow_id: 目标工作流 UUID
        body: 更新工作流请求对象

    返回:
        更新后的工作流详情 WorkflowDetail 对象
    """
    wf = await _get_workflow_or_404(db, workspace_id, workflow_id)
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
    workspace_id: uuid.UUID,
    workflow_id: uuid.UUID,
) -> None:
    """
    软删除指定工作流：将其状态标记为 archived，保留历史记录并释放工作空间配额。

    参数:
        db: 异步数据库会话
        workspace_id: 所属工作空间 ID
        workflow_id: 目标工作流 UUID

    返回:
        None
    """
    wf = await _get_workflow_or_404(db, workspace_id, workflow_id)
    wf.status = "archived"
    await db.commit()


async def validate_workflow(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    workflow_id: uuid.UUID,
    body: WorkflowValidateRequest | None = None,
) -> WorkflowValidateResult:
    """
    校验指定工作流的 Graph DSL

    参数:
        db: 异步数据库会话
        workspace_id: 当前工作空间 ID
        workflow_id: 工作流 ID
        body: 可选请求体；若传入 draft_graph 则优先校验它，否则校验库里的草稿

    返回:
        WorkflowValidateResult（含 valid 布尔值与精确到 node_id 的错误列表）
    """
    wf = await _get_workflow_or_404(db, workspace_id, workflow_id)

    target_graph = (
        body.draft_graph
        if body is not None and body.draft_graph is not None
        else wf.draft_graph
    )

    return validate_graph(target_graph)


async def prepare_workflow_run(
    workspace_id: uuid.UUID,
    workflow_id: uuid.UUID,
    body: WorkflowRunRequest,
) -> tuple[GraphDSL, uuid.UUID | None]:
    """
    运行前置校验：防越权查出工作流 -> 按 mode 取草稿或冻结发布快照 -> 静态校验 DSL -> 返回 (GraphDSL, version_id)。
    校验不通过直接抛 BusinessError(400)，不会创建无效的运行记录。
    """
    async with AsyncSessionLocal() as db:
        wf = await _get_workflow_or_404(db, workspace_id, workflow_id)
        version_id: uuid.UUID | None = None

        if body.mode == "published":
            if wf.published_version_id is None:
                raise BusinessError("工作流尚未发布任何版本，请先发布后再运行", code=400)
            ver = (
                await db.execute(
                    select(WorkflowVersion).where(
                        WorkflowVersion.id == wf.published_version_id,
                        WorkflowVersion.workflow_id == workflow_id,
                        WorkflowVersion.workspace_id == workspace_id,
                    )
                )
            ).scalar_one_or_none()
            if ver is None:
                raise BusinessError("发布版本快照不存在", code=404)
            target_graph = ver.graph_snapshot
            version_id = ver.id
        else:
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

        return GraphDSL.model_validate(target_graph), version_id


async def list_workflow_runs(
    db: AsyncSession,
    workspace_id: uuid.UUID,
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
    await _get_workflow_or_404(db, workspace_id, workflow_id)

    page_size = max(1, min(limit, 20))

    stmt = (
        select(WorkflowRun)
        .options(
            defer(WorkflowRun.inputs),
            defer(WorkflowRun.outputs),
            defer(WorkflowRun.interrupt_payload),
        )
        .where(
            WorkflowRun.workspace_id == workspace_id,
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
    workspace_id: uuid.UUID,
    workflow_id: uuid.UUID,
    run_id: uuid.UUID,
) -> dict[str, Any]:
    """
    按 run_id 按需拉取该次运行的节点明细轨迹 JSON（同时校验 workspace_id + workflow_id + run_id 防 IDOR 越权）。

    参数:
        db: 异步数据库会话
        workspace_id: 当前工作空间 ID
        workflow_id: 工作流 ID
        run_id: 运行记录 ID

    返回:
        追踪信息字典，包含节点执行状态、日志等；若尚未落盘 Trace，返回空轨迹而不是报错
    """
    stmt = select(WorkflowRun).where(
        WorkflowRun.id == run_id,
        WorkflowRun.workflow_id == workflow_id,
        WorkflowRun.workspace_id == workspace_id,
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


# 人工介入挂起超时上限：超过 24 小时未审批自动标记为 expired（对照 workflow.md 安全要求）
HUMAN_APPROVAL_EXPIRE_HOURS = 24


async def prepare_workflow_resume(
    workspace_id: uuid.UUID,
    workflow_id: uuid.UUID,
    run_id: uuid.UUID,
    draft_graph: dict[str, Any] | None = None,
) -> GraphDSL:
    """
    审批恢复前置校验（独立短事务）：
    1. 防越权校验 workspace_id + workflow_id + run_id；
    2. 校验状态必须为 waiting_human，且未超过 24 小时过期阈值；
    3. 将状态切回 running 并清空 interrupt_payload，返回可编译的 GraphDSL。
    """
    async with AsyncSessionLocal() as db:
        wf = await _get_workflow_or_404(db, workspace_id, workflow_id)
        stmt = select(WorkflowRun).where(
            WorkflowRun.id == run_id,
            WorkflowRun.workflow_id == workflow_id,
            WorkflowRun.workspace_id == workspace_id,
        )
        run = (await db.execute(stmt)).scalar_one_or_none()
        if run is None:
            raise BusinessError("运行记录不存在", code=404)
        if run.status != "waiting_human":
            raise BusinessError(f"当前运行状态为 {run.status}，无法恢复审批", code=400)

        # 24 小时过期拦截：超期直接落库 expired 并拒绝恢复
        now = datetime.datetime.now(datetime.UTC)
        if (now - run.updated_at) > datetime.timedelta(
            hours=HUMAN_APPROVAL_EXPIRE_HOURS
        ):
            run.status = "expired"
            run.finished_at = now
            await db.commit()
            raise BusinessError(
                f"该人工审批已超过 {HUMAN_APPROVAL_EXPIRE_HOURS} 小时并自动过期",
                code=400,
            )

        target_graph = draft_graph if draft_graph is not None else wf.draft_graph
        dsl = GraphDSL.model_validate(target_graph)

        run.status = "running"
        run.interrupt_payload = None
        await db.commit()
        return dsl


async def prepare_workflow_retry(
    workspace_id: uuid.UUID,
    workflow_id: uuid.UUID,
    run_id: uuid.UUID,
    draft_graph: dict[str, Any] | None = None,
) -> GraphDSL:
    """
    失败断点续跑前置校验（独立短事务）：
    校验运行记录归属且状态为 failed，切回 running 并清空 error_message。
    """
    async with AsyncSessionLocal() as db:
        wf = await _get_workflow_or_404(db, workspace_id, workflow_id)
        stmt = select(WorkflowRun).where(
            WorkflowRun.id == run_id,
            WorkflowRun.workflow_id == workflow_id,
            WorkflowRun.workspace_id == workspace_id,
        )
        run = (await db.execute(stmt)).scalar_one_or_none()
        if run is None:
            raise BusinessError("运行记录不存在", code=404)
        if run.status != "failed":
            raise BusinessError(f"仅失败状态支持断点重试（当前状态：{run.status}）", code=400)

        target_graph = draft_graph if draft_graph is not None else wf.draft_graph
        dsl = GraphDSL.model_validate(target_graph)

        run.status = "running"
        run.error_message = None
        run.finished_at = None
        await db.commit()
        return dsl


async def cancel_workflow_run(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    workflow_id: uuid.UUID,
    run_id: uuid.UUID,
) -> None:
    """
    主动取消运行中或挂起等待审批的实例，将状态落库为 cancelled。
    """
    stmt = select(WorkflowRun).where(
        WorkflowRun.id == run_id,
        WorkflowRun.workflow_id == workflow_id,
        WorkflowRun.workspace_id == workspace_id,
    )
    run = (await db.execute(stmt)).scalar_one_or_none()
    if run is None:
        raise BusinessError("运行记录不存在", code=404)
    if run.status not in ("queued", "running", "waiting_human"):
        raise BusinessError(f"当前状态为 {run.status}，无法取消", code=400)

    run.status = "cancelled"
    run.finished_at = datetime.datetime.now(datetime.UTC)
    await db.commit()


async def publish_workflow(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    workflow_id: uuid.UUID,
    user_id: uuid.UUID,
    body: WorkflowPublishRequest | None = None,
) -> WorkflowVersionInfo:
    """
    静态校验草稿并冻结生成一条不可变发布版本快照（version 自动递增 1, 2, 3...）。
    """
    wf = await _get_workflow_or_404(db, workspace_id, workflow_id)

    validation = validate_graph(wf.draft_graph)
    if not validation.valid:
        first_msg = (
            validation.errors[0].message if validation.errors else "工作流配置不合法"
        )
        raise BusinessError(f"发布失败，工作流校验未通过: {first_msg}", code=400)

    # 查询当前最大版本号并 +1
    max_ver = (
        await db.execute(
            select(func.coalesce(func.max(WorkflowVersion.version), 0)).where(
                WorkflowVersion.workflow_id == workflow_id
            )
        )
    ).scalar_one()

    ver = WorkflowVersion(
        id=generate_uuid7(),
        workspace_id=workspace_id,
        workflow_id=workflow_id,
        version=int(max_ver) + 1,
        graph_snapshot=wf.draft_graph,
        changelog=body.changelog if body else None,
        created_by=user_id,
    )
    db.add(ver)
    wf.status = "published"
    wf.published_version_id = ver.id
    await db.commit()
    await db.refresh(ver)
    return WorkflowVersionInfo.model_validate(ver)
