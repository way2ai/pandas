"""
工作流模块核心业务逻辑层（不依赖 FastAPI HTTP 对象，纯业务规则）
"""

import datetime
import hashlib
import hmac
import secrets
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import (  # func 用于构造 SQL 聚合函数，如 func.count()；update 用于构造原子 CAS UPDATE 语句
    String,
    case,
    cast,
    func,
    select,
    tuple_,
    update,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import (
    defer,  # defer 延迟加载指定列：生成 SELECT 时直接跳过该列，PG 不读 TOAST 表！
)

from app.core.response import BusinessError
from app.extensions.database import AsyncSessionLocal
from app.extensions.elasticsearch import es_trace_storage
from app.models.base import generate_uuid7
from app.models.workflow import Workflow, WorkflowRun, WorkflowTrigger, WorkflowVersion
from app.modules.workflow.engine.cron_scheduler import validate_and_compute_next_run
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
    WorkflowMetricsResult,
    WorkflowPublishRequest,
    WorkflowRunDetail,
    WorkflowRunFeedbackRequest,
    WorkflowRunListItem,
    WorkflowRunListResult,
    WorkflowRunRequest,
    WorkflowTriggerCreatedResult,
    WorkflowTriggerCreateRequest,
    WorkflowTriggerItem,
    WorkflowTriggerUpdateRequest,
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
    按需更新指定工作流的名称、描述或画布草稿（带数据库层原子乐观锁 CAS 校验）。

    核心设计思想（为什么不在 Python 内存里先 SELECT 再比对版本号？）：
    若先 SELECT 再在 Python 中判断 `if wf.draft_version != expected_version`，两个并发请求
    可能同时读到旧版本并通过检查，产生 TOCTOU（Time-of-Check to Time-of-Use）竞态覆盖。
    改用单条原子 SQL `UPDATE ... WHERE draft_version = :expected_version RETURNING *` 后，
    PostgreSQL 会对命中行加行级排他锁，确保同一时刻只有一个请求能把版本从 N 推进到 N+1；
    同时正常路径只需 1 次数据库往返（O(log N) 主键索引定位），性能优于先查后改。

    参数:
        db: 异步数据库会话
        workspace_id: 所属工作空间 ID
        workflow_id: 目标工作流 UUID
        body: 更新工作流请求对象（传入 expected_version 时启用严格乐观锁校验）

    返回:
        更新后的工作流详情 WorkflowDetail 对象（包含递增后的最新 draft_version）

    异常:
        BusinessError(404): 工作流不存在、无权限或已归档
        BusinessError(409): 传入的 expected_version 与数据库当前版本不一致（发生并发编辑冲突）
    """
    # 1. 构造本次原子更新的字段字典：
    #    - draft_version 始终使用 SQL 表达式 `Workflow.draft_version + 1` 在数据库端原子自增
    #    - Core update() 不会触发 ORM 的 onupdate 钩子，因此显式刷新 updated_at
    values: dict[str, Any] = {
        "draft_version": Workflow.draft_version + 1,
        "updated_at": datetime.datetime.now(datetime.UTC),
    }
    if body.name is not None:
        values["name"] = body.name
    if body.description is not None:
        values["description"] = body.description
    if body.draft_graph is not None:
        values["draft_graph"] = body.draft_graph

    # 2. 构造防越权 + 乐观锁 WHERE 条件列表（*conditions 解包传入 .where()）
    conditions = [
        Workflow.id == workflow_id,
        Workflow.workspace_id == workspace_id,
        Workflow.status != "archived",
    ]
    if body.expected_version is not None:
        # 乐观锁核心 CAS 条件：只有当数据库当前版本号等于前端提交的期望版本号时才允许写入
        conditions.append(Workflow.draft_version == body.expected_version)

    # 3. 执行单条原子 UPDATE ... RETURNING *，直接拿回更新后的最新整行数据
    stmt = update(Workflow).where(*conditions).values(**values).returning(Workflow)
    result = await db.execute(stmt)
    wf = result.scalar_one_or_none()

    if wf is None:
        # 4. 未命中更新行时的精准归因：
        #    - 若带了 expected_version，先复查工作流是否存在（防 IDOR：不存在或无权一律抛 404）
        #    - 若工作流存在，说明是 draft_version 已被其他窗口/协作者抢先递增，抛出 409 冲突
        if body.expected_version is not None:
            current = await _get_workflow_or_404(db, workspace_id, workflow_id)
            raise BusinessError(
                f"画布草稿已被其他窗口或协作者修改（当前最新版本为 v{current.draft_version}），请刷新最新内容或选择强制覆盖",
                code=409,
            )
        raise BusinessError("工作流不存在", code=404)

    await db.commit()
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
                raise BusinessError(
                    "工作流尚未发布任何版本，请先发布后再运行", code=400
                )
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


async def get_workflow_run_detail(
    *,
    workspace_id: uuid.UUID,
    workflow_id: uuid.UUID,
    run_id: uuid.UUID,
) -> WorkflowRunDetail:
    """
    查询单次工作流运行的完整详情（含状态、inputs、outputs、interrupt_payload 与耗时统计）。
    供 `async` 模式调用方轮询 `GET /api/workflows/{workflow_id}/runs/{run_id}` 及幂等命中回查使用。

    参数:
        workspace_id: 所属工作空间 ID（防 IDOR 跨空间越权）
        workflow_id: 工作流 ID
        run_id: 运行实例 UUID

    返回:
        WorkflowRunDetail 响应模型；记录不存在或不属于该空间/工作流时抛 404 BusinessError
    """
    async with AsyncSessionLocal() as db:
        stmt = select(WorkflowRun).where(
            WorkflowRun.id == run_id,
            WorkflowRun.workflow_id == workflow_id,
            WorkflowRun.workspace_id == workspace_id,
        )
        run = (await db.execute(stmt)).scalar_one_or_none()
        if run is None:
            raise BusinessError("运行记录不存在", code=404)
        return WorkflowRunDetail.model_validate(run)


async def get_run_status(run_id: uuid.UUID) -> str | None:
    """
    轻量读取单条运行记录的当前状态（仅查 status 单列，供 RabbitMQ 消费端判断是否已被取消）。

    参数:
        run_id: 运行实例 UUID

    返回:
        状态字符串（queued / running / cancelled 等），不存在时返回 None
    """
    async with AsyncSessionLocal() as db:
        stmt = select(WorkflowRun.status).where(WorkflowRun.id == run_id)
        return (await db.execute(stmt)).scalar_one_or_none()


async def load_dsl_for_async_job(
    *,
    workspace_id: uuid.UUID,
    workflow_id: uuid.UUID,
    version_id: uuid.UUID | None,
    mode: str,
) -> GraphDSL:
    """
    为 RabbitMQ 消费端加载并校验可执行的工作流 GraphDSL。
    （消息体不携带大体积画布 JSON，消费时按 version_id 或草稿按需加载，减轻 MQ 带宽与内存压力）

    参数:
        workspace_id: 工作空间 ID
        workflow_id: 工作流 ID
        version_id: 发布版本快照 ID（published 模式下必填）
        mode: 运行模式（published / debug）

    返回:
        校验通过的 GraphDSL 实例
    """
    async with AsyncSessionLocal() as db:
        if mode == "published" and version_id is not None:
            ver = (
                await db.execute(
                    select(WorkflowVersion).where(
                        WorkflowVersion.id == version_id,
                        WorkflowVersion.workflow_id == workflow_id,
                        WorkflowVersion.workspace_id == workspace_id,
                    )
                )
            ).scalar_one_or_none()
            if ver is None:
                raise BusinessError("发布版本快照不存在", code=404)
            target_graph = ver.graph_snapshot
        else:
            wf = await _get_workflow_or_404(db, workspace_id, workflow_id)
            target_graph = wf.draft_graph

        validation = validate_graph(target_graph)
        if not validation.valid:
            first_msg = (
                validation.errors[0].message
                if validation.errors
                else "工作流配置不合法"
            )
            raise BusinessError(f"工作流校验失败: {first_msg}", code=400)
        return GraphDSL.model_validate(target_graph)


def _resolve_time_window(
    time_range: str | None = None,
    start_date: datetime.date | None = None,
    end_date: datetime.date | None = None,
) -> tuple[datetime.datetime | None, datetime.datetime | None]:
    """
    解析时间筛选条件：支持 today / 7d / 30d 或自定义日期区间（强制校验跨度 <= 30 天）。
    """
    now = datetime.datetime.now(datetime.UTC)
    if start_date or end_date:
        if not (start_date and end_date):
            raise BusinessError(
                "自定义时间范围必须同时传入 start_date 和 end_date", code=400
            )
        if end_date < start_date:
            raise BusinessError("end_date 不能早于 start_date", code=400)
        if (end_date - start_date).days > 30:
            raise BusinessError("自定义统计区间不能超过 30 天", code=400)
        start_dt = datetime.datetime.combine(
            start_date, datetime.time.min, tzinfo=datetime.UTC
        )
        end_dt = datetime.datetime.combine(
            end_date, datetime.time.max, tzinfo=datetime.UTC
        )
        return start_dt, end_dt

    if time_range == "today":
        start_dt = now.replace(hour=0, minute=0, second=0, microsecond=0)
        return start_dt, now
    if time_range == "7d":
        return now - datetime.timedelta(days=7), now
    if time_range == "30d":
        return now - datetime.timedelta(days=30), now
    return None, None


async def list_workflow_runs(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    workflow_id: uuid.UUID,
    *,
    cursor: str | None = None,
    limit: int = 10,
    time_range: str | None = None,
    status: str | None = None,
    conversation_id: str | None = None,
) -> WorkflowRunListResult:
    """
    游标分页查询工作流运行历史（强制上限 max_limit=20，支持 today/7d/30d 筛选，且 defer 跳过大 JSONB 字段）。
    """
    await _get_workflow_or_404(db, workspace_id, workflow_id)

    page_size = max(1, min(limit, 20))
    start_dt, end_dt = _resolve_time_window(time_range=time_range)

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

    if start_dt is not None:
        stmt = stmt.where(WorkflowRun.created_at >= start_dt)
    if end_dt is not None:
        stmt = stmt.where(WorkflowRun.created_at <= end_dt)
    if status:
        stmt = stmt.where(WorkflowRun.status == status)
    if conversation_id:
        stmt = stmt.where(WorkflowRun.conversation_id == conversation_id)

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

    # 若尚未写入 ES8 Trace，返回空轨迹而不是报错
    if not run.trace_object_key:
        return {"run_id": str(run.id), "events": []}

    # 原生异步按 "{index_name}/{run_id}" 做 ES8 主键 O(1) 直查（无需线程池）
    trace = await es_trace_storage.load_trace(run.trace_object_key)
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
            raise BusinessError(
                f"仅失败状态支持断点重试（当前状态：{run.status}）", code=400
            )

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


async def submit_run_feedback(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    workflow_id: uuid.UUID,
    run_id: uuid.UUID,
    body: WorkflowRunFeedbackRequest,
) -> None:
    """提交单次运行的用户满意/不满意反馈（防 IDOR 越权校验三元组）"""
    stmt = select(WorkflowRun).where(
        WorkflowRun.id == run_id,
        WorkflowRun.workflow_id == workflow_id,
        WorkflowRun.workspace_id == workspace_id,
    )
    run = (await db.execute(stmt)).scalar_one_or_none()
    if run is None:
        raise BusinessError("运行记录不存在", code=404)

    run.feedback = body.feedback
    run.feedback_comment = body.comment
    await db.commit()


async def get_workflow_metrics(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    workflow_id: uuid.UUID,
    *,
    time_range: str | None = "7d",
    start_date: datetime.date | None = None,
    end_date: datetime.date | None = None,
) -> WorkflowMetricsResult:
    """
    5 大监控指标 SQL 聚合查询（全量在 PG 中 COUNT/SUM/AVG 完成，只返回 1 行汇总，绝不拉进内存算！）。
    """
    await _get_workflow_or_404(db, workspace_id, workflow_id)
    start_dt, end_dt = _resolve_time_window(
        time_range=time_range, start_date=start_date, end_date=end_date
    )

    session_expr = func.coalesce(
        WorkflowRun.conversation_id, cast(WorkflowRun.id, String)
    )

    stmt = select(
        func.count(WorkflowRun.id).label("total_runs"),
        func.count(func.distinct(session_expr)).label("total_sessions"),
        func.count(func.distinct(WorkflowRun.end_user_id)).label("active_users"),
        func.coalesce(func.avg(WorkflowRun.duration_ms), 0.0).label("avg_duration_ms"),
        func.coalesce(
            func.sum(case((WorkflowRun.feedback == "like", 1), else_=0)), 0
        ).label("like_count"),
        func.coalesce(
            func.sum(case((WorkflowRun.feedback == "dislike", 1), else_=0)), 0
        ).label("dislike_count"),
        func.coalesce(func.sum(WorkflowRun.total_tokens_in), 0).label(
            "total_tokens_in"
        ),
        func.coalesce(func.sum(WorkflowRun.total_tokens_out), 0).label(
            "total_tokens_out"
        ),
        func.coalesce(func.sum(WorkflowRun.total_cost_usd), Decimal("0")).label(
            "total_cost_usd"
        ),
    ).where(
        WorkflowRun.workspace_id == workspace_id,
        WorkflowRun.workflow_id == workflow_id,
    )

    if start_dt is not None:
        stmt = stmt.where(WorkflowRun.created_at >= start_dt)
    if end_dt is not None:
        stmt = stmt.where(WorkflowRun.created_at <= end_dt)

    row = (await db.execute(stmt)).one()
    total_runs = int(row.total_runs)
    total_sessions = int(row.total_sessions)
    like_count = int(row.like_count)
    dislike_count = int(row.dislike_count)
    feedback_total = like_count + dislike_count

    return WorkflowMetricsResult(
        total_runs=total_runs,
        total_sessions=total_sessions,
        active_users=int(row.active_users),
        avg_turns_per_session=round(total_runs / total_sessions, 2)
        if total_sessions > 0
        else 0.0,
        avg_duration_ms=round(float(row.avg_duration_ms), 1),
        like_count=like_count,
        dislike_count=dislike_count,
        like_rate=round(like_count / feedback_total * 100, 1)
        if feedback_total > 0
        else 0.0,
        dislike_rate=round(dislike_count / feedback_total * 100, 1)
        if feedback_total > 0
        else 0.0,
        total_tokens_in=int(row.total_tokens_in),
        total_tokens_out=int(row.total_tokens_out),
        total_cost_usd=Decimal(row.total_cost_usd),
    )


def _hash_secret(secret: str) -> str:
    """将 Webhook Secret 做 SHA-256 哈希，数据库绝不存明文密钥"""
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


async def create_workflow_trigger(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    workflow_id: uuid.UUID,
    body: WorkflowTriggerCreateRequest,
) -> WorkflowTriggerCreatedResult:
    """为工作流创建外部触发器（Webhook 自动签发一次性明文 Secret，仅存哈希）"""
    await _get_workflow_or_404(db, workspace_id, workflow_id)

    cfg = dict(body.config)
    plain_secret: str | None = None
    if body.trigger_type == "webhook":
        plain_secret = f"whsec_{secrets.token_urlsafe(24)}"
        cfg["secret_hash"] = _hash_secret(plain_secret)
    elif body.trigger_type == "api_key":
        # 为开放 API 触发器生成一次性明文密钥（仅存哈希 + 前后缀脱敏预览，与 Webhook 同等安全标准）
        plain_secret = f"app-{secrets.token_urlsafe(24)}"
        cfg["secret_hash"] = _hash_secret(plain_secret)
        cfg["key_preview"] = f"{plain_secret[:10]}...{plain_secret[-4:]}"
    elif body.trigger_type == "cron":
        # 严格校验 5 段 Cron 表达式并初始化下一次触发时间（默认按 Asia/Shanghai 解释）
        cleaned_expr, tz_name, next_iso = validate_and_compute_next_run(
            str(cfg.get("cron") or ""),
            timezone_name=cfg.get("timezone"),
        )
        cfg["cron"] = cleaned_expr
        cfg["timezone"] = tz_name
        cfg["next_run_at"] = next_iso

    trigger = WorkflowTrigger(
        id=generate_uuid7(),
        workspace_id=workspace_id,
        workflow_id=workflow_id,
        trigger_type=body.trigger_type,
        enabled=body.enabled,
        config=cfg,
    )
    db.add(trigger)
    await db.commit()
    await db.refresh(trigger)

    # 返回时剔除内部 secret_hash，仅在本次创建响应里给出一次性明文 webhook_secret
    safe_cfg = {k: v for k, v in trigger.config.items() if k != "secret_hash"}
    return WorkflowTriggerCreatedResult(
        id=trigger.id,
        workflow_id=trigger.workflow_id,
        trigger_type=trigger.trigger_type,
        enabled=trigger.enabled,
        config=safe_cfg,
        created_at=trigger.created_at,
        updated_at=trigger.updated_at,
        webhook_secret=plain_secret,
        webhook_url=f"/api/hooks/workflows/{trigger.id}"
        if body.trigger_type == "webhook"
        else None,
    )


async def list_workflow_triggers(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    workflow_id: uuid.UUID,
) -> list[WorkflowTriggerItem]:
    """查询指定工作流的外部触发器列表（脱敏隐藏 secret_hash）"""
    await _get_workflow_or_404(db, workspace_id, workflow_id)
    stmt = (
        select(WorkflowTrigger)
        .where(
            WorkflowTrigger.workspace_id == workspace_id,
            WorkflowTrigger.workflow_id == workflow_id,
        )
        .order_by(WorkflowTrigger.created_at.desc())
    )
    rows = (await db.execute(stmt)).scalars().all()
    items: list[WorkflowTriggerItem] = []
    for t in rows:
        safe_cfg = {k: v for k, v in (t.config or {}).items() if k != "secret_hash"}
        items.append(
            WorkflowTriggerItem(
                id=t.id,
                workflow_id=t.workflow_id,
                trigger_type=t.trigger_type,
                enabled=t.enabled,
                config=safe_cfg,
                created_at=t.created_at,
                updated_at=t.updated_at,
            )
        )
    return items


async def update_workflow_trigger(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    workflow_id: uuid.UUID,
    trigger_id: uuid.UUID,
    body: WorkflowTriggerUpdateRequest,
) -> WorkflowTriggerItem:
    """启用或停用指定外部触发器（校验三元组防 IDOR 越权）"""
    stmt = select(WorkflowTrigger).where(
        WorkflowTrigger.id == trigger_id,
        WorkflowTrigger.workflow_id == workflow_id,
        WorkflowTrigger.workspace_id == workspace_id,
    )
    trigger = (await db.execute(stmt)).scalar_one_or_none()
    if trigger is None:
        raise BusinessError("触发器不存在", code=404)

    was_enabled = trigger.enabled
    trigger.enabled = body.enabled
    # 当 Cron 触发器从停用重新启用时，基于当前时间重新计算 next_run_at，避免补跑停用期间的历史积压
    if trigger.trigger_type == "cron" and not was_enabled and body.enabled:
        cfg = dict(trigger.config or {})
        cleaned_expr, tz_name, next_iso = validate_and_compute_next_run(
            str(cfg.get("cron") or ""),
            timezone_name=cfg.get("timezone"),
        )
        cfg["cron"] = cleaned_expr
        cfg["timezone"] = tz_name
        cfg["next_run_at"] = next_iso
        trigger.config = cfg
    await db.commit()
    await db.refresh(trigger)

    safe_cfg = {k: v for k, v in (trigger.config or {}).items() if k != "secret_hash"}
    return WorkflowTriggerItem(
        id=trigger.id,
        workflow_id=trigger.workflow_id,
        trigger_type=trigger.trigger_type,
        enabled=trigger.enabled,
        config=safe_cfg,
        created_at=trigger.created_at,
        updated_at=trigger.updated_at,
    )


async def delete_workflow_trigger(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    workflow_id: uuid.UUID,
    trigger_id: uuid.UUID,
) -> None:
    """删除指定外部触发器（校验三元组防 IDOR 越权）"""
    stmt = select(WorkflowTrigger).where(
        WorkflowTrigger.id == trigger_id,
        WorkflowTrigger.workflow_id == workflow_id,
        WorkflowTrigger.workspace_id == workspace_id,
    )
    trigger = (await db.execute(stmt)).scalar_one_or_none()
    if trigger is None:
        raise BusinessError("触发器不存在", code=404)

    await db.delete(trigger)
    await db.commit()


async def verify_workflow_api_key(
    workflow_id: uuid.UUID,
    raw_api_key: str,
) -> tuple[uuid.UUID, str]:
    """
    校验工作流开放 API 密钥（app-xxx）：
    按 SHA-256 哈希常量时间比对 workflow_triggers 中已启用的 api_key 记录。

    参数:
        workflow_id: 目标工作流 UUID
        raw_api_key: 请求头传入的明文 API 密钥（不含 "Bearer " 前缀）

    返回:
        (workspace_id, caller_id) 元组；校验失败抛出 BusinessError(401)
    """
    provided_hash = _hash_secret(raw_api_key)
    async with AsyncSessionLocal() as db:
        rows = (
            (
                await db.execute(
                    select(WorkflowTrigger).where(
                        WorkflowTrigger.workflow_id == workflow_id,
                        WorkflowTrigger.trigger_type == "api_key",
                        WorkflowTrigger.enabled.is_(True),
                    )
                )
            )
            .scalars()
            .all()
        )

        for trigger in rows:
            expected_hash = (trigger.config or {}).get("secret_hash")
            if expected_hash and secrets.compare_digest(provided_hash, expected_hash):
                return trigger.workspace_id, f"api_key:{trigger.id}"

    raise BusinessError("API 密钥无效或已停用", code=401)


async def verify_and_prepare_webhook(
    trigger_id: uuid.UUID,
    raw_body: bytes,
    provided_secret: str | None,
    provided_signature: str | None,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID | None, GraphDSL]:
    """
    公开 Webhook 验签 + 加载已发布快照（未发布时降级草稿）：
    支持 X-Webhook-Secret 直接比对哈希，或 X-Webhook-Signature（HMAC-SHA256）。
    """
    async with AsyncSessionLocal() as db:
        trigger = (
            await db.execute(
                select(WorkflowTrigger).where(
                    WorkflowTrigger.id == trigger_id,
                    WorkflowTrigger.trigger_type == "webhook",
                    WorkflowTrigger.enabled.is_(True),
                )
            )
        ).scalar_one_or_none()
        if trigger is None:
            raise BusinessError("Webhook 触发器不存在或已停用", code=404)

        expected_hash = (trigger.config or {}).get("secret_hash")
        if expected_hash:
            verified = False
            if provided_secret and secrets.compare_digest(
                _hash_secret(provided_secret), expected_hash
            ):
                verified = True
            elif provided_signature:
                # 兼容 HMAC-SHA256(secret_hash, raw_body) 签名校验
                mac = hmac.new(
                    expected_hash.encode("utf-8"), raw_body, hashlib.sha256
                ).hexdigest()
                if secrets.compare_digest(mac, provided_signature):
                    verified = True
            if not verified:
                raise BusinessError("Webhook 签名或密钥校验失败", code=401)

        wf = await _get_workflow_or_404(db, trigger.workspace_id, trigger.workflow_id)
        version_id: uuid.UUID | None = None
        target_graph = wf.draft_graph
        if wf.published_version_id is not None:
            ver = (
                await db.execute(
                    select(WorkflowVersion).where(
                        WorkflowVersion.id == wf.published_version_id,
                        WorkflowVersion.workspace_id == trigger.workspace_id,
                    )
                )
            ).scalar_one_or_none()
            if ver is not None:
                target_graph = ver.graph_snapshot
                version_id = ver.id

        validation = validate_graph(target_graph)
        if not validation.valid:
            raise BusinessError("目标工作流校验未通过，无法触发", code=400)

        return (
            trigger.workspace_id,
            trigger.workflow_id,
            version_id,
            GraphDSL.model_validate(target_graph),
        )
