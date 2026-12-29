import asyncio
import datetime
import re
import uuid
from typing import Annotated, Literal
from urllib.parse import unquote

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.configs.settings import settings
from app.core.deps import (
    WorkspaceContext,
    get_current_user,
    get_current_workspace,
)
from app.core.response import BusinessError, ok
from app.extensions import cache
from app.extensions.database import AsyncSessionLocal, get_db
from app.extensions.rabbitmq import WorkflowAsyncJob, workflow_rabbitmq
from app.extensions.storage import workflow_file_storage
from app.models.base import generate_uuid7
from app.modules.workflow import service
from app.modules.workflow.engine.limiter import workflow_limiter
from app.modules.workflow.engine.runner import (
    cancel_active_task,
    create_run_record,
    execute_workflow_run,
    mark_run_failed,
    register_active_task,
)
from app.modules.workflow.engine.sse import SSEStream
from app.modules.workflow.schemas import (
    WorkflowCreateRequest,
    WorkflowPublishRequest,
    WorkflowResumeRequest,
    WorkflowRetryRequest,
    WorkflowRunFeedbackRequest,
    WorkflowRunRequest,
    WorkflowTriggerCreateRequest,
    WorkflowTriggerUpdateRequest,
    WorkflowUpdateRequest,
    WorkflowValidateRequest,
)

# 统一路由前缀 /workflows，加上 main.py 的 /api 后完整路径为 /api/workflows
router = APIRouter(prefix="/workflows", tags=["workflow"])
# 公开外部 Webhook 触发路由：/api/hooks/workflows/{trigger_id}
hooks_router = APIRouter(prefix="/hooks/workflows", tags=["workflow-hooks"])


@router.post("")
async def create_workflow(
    body: WorkflowCreateRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    # 防线 1：依赖注入自动校验 JWT + X-Way2ai-Workspace-Id 成员归属，拿到可信空间上下文
    ctx: Annotated[WorkspaceContext, Depends(get_current_workspace)],
):
    """
    创建新工作流接口，自动初始化默认画布草稿。

    参数:
        body: 创建工作流请求体（名称与描述）
        db: 依赖注入的异步数据库会话
        ctx: 经成员校验的工作空间上下文（含 workspace_id、user、role）

    返回:
        统一成功响应字典，data 为新创建的工作流详情 JSON 字典
    """
    result = await service.create_workflow(
        db, workspace_id=ctx.workspace_id, owner_id=ctx.user.id, body=body
    )
    return ok(result.model_dump(mode="json"))


@router.get("")
async def list_workflows(
    db: Annotated[AsyncSession, Depends(get_db)],
    ctx: Annotated[WorkspaceContext, Depends(get_current_workspace)],
):
    """
    获取当前工作空间下所有未归档工作流列表及配额使用情况接口。

    参数:
        db: 依赖注入的异步数据库会话
        ctx: 当前工作空间上下文

    返回:
        统一成功响应字典，data 为包含 items、used、limit 的列表结果字典
    """
    result = await service.list_workflows(db, workspace_id=ctx.workspace_id)
    return ok(result.model_dump(mode="json"))


@router.get("/{workflow_id}")
async def get_workflow(
    workflow_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    ctx: Annotated[WorkspaceContext, Depends(get_current_workspace)],
):
    """
    获取单个工作流详情接口（含完整画布草稿 draft_graph）。

    参数:
        workflow_id: 路径参数，目标工作流的 UUID
        db: 依赖注入的异步数据库会话
        ctx: 当前工作空间上下文

    返回:
        统一成功响应字典，data 为工作流详情 JSON 字典
    """
    result = await service.get_workflow(
        db, workspace_id=ctx.workspace_id, workflow_id=workflow_id
    )
    return ok(result.model_dump(mode="json"))


@router.put("/{workflow_id}")
async def update_workflow(
    workflow_id: uuid.UUID,
    body: WorkflowUpdateRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    ctx: Annotated[WorkspaceContext, Depends(get_current_workspace)],
):
    """
    更新指定工作流的名称、描述或画布草稿接口。

    参数:
        workflow_id: 路径参数，目标工作流的 UUID
        body: 更新工作流请求体（仅传入需要修改的字段）
        db: 依赖注入的异步数据库会话
        ctx: 当前工作空间上下文

    返回:
        统一成功响应字典，data 为更新后的工作流详情 JSON 字典
    """
    result = await service.update_workflow(
        db, workspace_id=ctx.workspace_id, workflow_id=workflow_id, body=body
    )
    return ok(result.model_dump(mode="json"))


@router.delete("/{workflow_id}")
async def delete_workflow(
    workflow_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    ctx: Annotated[WorkspaceContext, Depends(get_current_workspace)],
):
    """
    删除（软归档）指定工作流接口。

    参数:
        workflow_id: 路径参数，目标工作流的 UUID
        db: 依赖注入的异步数据库会话
        ctx: 当前工作空间上下文

    返回:
        统一成功响应字典，data 为 None，message 为 "删除成功"
    """
    await service.delete_workflow(
        db, workspace_id=ctx.workspace_id, workflow_id=workflow_id
    )
    return ok(None, message="删除成功")


@router.post("/{workflow_id}/validate")
async def validate_workflow(
    workflow_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    ctx: Annotated[WorkspaceContext, Depends(get_current_workspace)],
    body: WorkflowValidateRequest | None = None,
):
    """
    校验工作流 DSL 配置接口。

    参数:
        workflow_id: 目标工作流 UUID
        db: 异步数据库会话
        ctx: 当前工作空间上下文
        body: 可选画布草稿请求体

    返回:
        统一成功响应字典，data 为校验结果
    """
    result = await service.validate_workflow(
        db, workspace_id=ctx.workspace_id, workflow_id=workflow_id, body=body
    )
    return ok(result.model_dump(mode="json"))


@router.get("/{workflow_id}/runs")
async def workflow_runs(
    workflow_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    ctx: Annotated[WorkspaceContext, Depends(get_current_workspace)],
    cursor: str | None = None,
    limit: int = Query(default=10, ge=1, le=20),
    time_range: Literal["today", "7d", "30d"] | None = Query(default=None, alias="range"),
    status: str | None = None,
    conversation_id: str | None = None,
):
    result = await service.list_workflow_runs(
        db,
        workspace_id=ctx.workspace_id,
        workflow_id=workflow_id,
        cursor=cursor,
        limit=limit,
        time_range=time_range,
        status=status,
        conversation_id=conversation_id,
    )
    return ok(result.model_dump(mode="json"))


@router.get("/{workflow_id}/runs/{run_id}")
async def get_workflow_run(
    workflow_id: uuid.UUID,
    run_id: uuid.UUID,
    request: Request,
):
    """
    查询单次工作流运行详情（含状态、输出、耗时与 Token 统计）。
    复用双鉴权（开放 API Key `Bearer app-xxx` 与登录态 JWT），专门支撑 `async` 模式轮询结果。

    参数:
        workflow_id: 工作流 UUID
        run_id: 运行实例 UUID
        request: FastAPI 请求对象（用于解析鉴权头）

    返回:
        统一成功响应字典，data 为 WorkflowRunDetail 序列化结果
    """
    workspace_id, _, _ = await _resolve_run_auth(workflow_id, request)
    detail = await service.get_workflow_run_detail(
        workspace_id=workspace_id,
        workflow_id=workflow_id,
        run_id=run_id,
    )
    return ok(detail.model_dump(mode="json"))


@router.get("/{workflow_id}/runs/{run_id}/trace")
async def get_workflow_run_trace(
    workflow_id: uuid.UUID,
    run_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    ctx: Annotated[WorkspaceContext, Depends(get_current_workspace)],
):
    result = await service.get_workflow_run_trace(
        db, workspace_id=ctx.workspace_id, workflow_id=workflow_id, run_id=run_id
    )
    return ok(result)


async def _resolve_run_auth(
    workflow_id: uuid.UUID,
    request: Request,
) -> tuple[uuid.UUID, str, bool]:
    """
    工作流运行接口双鉴权解析器：
    1. 开放 API 密钥模式：Authorization / X-Way2ai-Authorization 为 "Bearer app-..."，
       直接校验 workflow_triggers 中的 api_key 哈希，无需额外传 X-Way2ai-Workspace-Id；
    2. 登录态 JWT 模式：走原有 get_current_user + get_current_workspace 成员归属校验。

    返回:
        (workspace_id, end_user_id, is_api_key)
    """
    auth_header = request.headers.get("X-Way2ai-Authorization") or request.headers.get(
        "Authorization"
    )
    if not auth_header:
        raise BusinessError("缺少鉴权请求头（Authorization 或 X-Way2ai-Authorization）", code=401)
    if not auth_header.startswith("Bearer "):
        raise BusinessError("无效的 Token 格式，应为 Bearer <token>", code=401)

    token = auth_header[7:].strip()
    if not token:
        raise BusinessError("Token 不能为空", code=401)

    # 分支 1：工作流专属 API Key（app- 开头）
    if token.startswith("app-"):
        workspace_id, caller_id = await service.verify_workflow_api_key(
            workflow_id, token
        )
        return workspace_id, caller_id, True

    # 分支 2：标准登录态 JWT（使用短事务校验后立刻释放 DB 连接，不占 SSE 期间连接池）
    raw_ws_id = request.headers.get("X-Way2ai-Workspace-Id")
    async with AsyncSessionLocal() as db:
        user = await get_current_user(db=db, authorization=f"Bearer {token}")
        ws_ctx = await get_current_workspace(
            current_user=user, db=db, raw_workspace_id=raw_ws_id
        )
        return ws_ctx.workspace_id, str(ws_ctx.user.id), False


# 允许上传的安全文件扩展名白名单（防止上传可执行脚本）
ALLOWED_UPLOAD_EXTENSIONS = frozenset(
    {
        ".txt",
        ".md",
        ".pdf",
        ".csv",
        ".json",
        ".doc",
        ".docx",
        ".xls",
        ".xlsx",
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".gif",
    }
)


@router.post("/{workflow_id}/files/upload")
async def upload_workflow_file(
    workflow_id: uuid.UUID,
    request: Request,
):
    """
    工作流 Web/API 附件上传接口（存入 MinIO 对象存储 + 自动配置到期删除 + Redis 限流）：
    - 校验工作流 Start 节点是否开启了 file_upload_enabled；
    - 采用原始二进制请求体 + X-File-Name 请求头，无需 python-multipart 依赖；
    - 返回的文件对象可直接放进 inputs.files（对应 {{startinput.files}}）。
    """
    workspace_id, caller_id, _ = await _resolve_run_auth(workflow_id, request)

    # 1. 限流校验（默认单用户每分钟最多上传 10 个文件，超限返回 429）
    allowed = await cache.check_file_upload_rate_limit(
        str(workspace_id),
        caller_id,
        limit=settings.FILE_UPLOAD_RATE_LIMIT_PER_MIN,
        window_seconds=60,
    )
    if not allowed:
        raise BusinessError(
            f"附件上传过于频繁（每分钟上限 {settings.FILE_UPLOAD_RATE_LIMIT_PER_MIN} 个），请稍后再试",
            code=429,
        )

    # 2. 校验工作流存在且 Start 节点已开启文件上传功能
    async with AsyncSessionLocal() as db:
        wf = await service.get_workflow(
            db, workspace_id=workspace_id, workflow_id=workflow_id
        )
    start_node = next(
        (n for n in wf.draft_graph.get("nodes", []) if n.get("type") == "start"),
        None,
    )
    start_cfg = (start_node or {}).get("data", {}).get("config", {})
    if not start_cfg.get("file_upload_enabled", False):
        raise BusinessError("当前工作流未开启文件上传功能，请在开始节点中启用", code=400)

    max_size_mb = int(start_cfg.get("max_file_size_mb") or 10)
    max_bytes = max(1, min(max_size_mb, 50)) * 1024 * 1024

    # 3. 校验文件名、扩展名白名单与体积上限
    raw_name = unquote(request.headers.get("X-File-Name", "attachment.bin")).strip()
    safe_name = re.sub(r"[^a-zA-Z0-9._\-\u4e00-\u9fa5]", "_", raw_name)[:120] or "file.bin"
    dot_idx = safe_name.rfind(".")
    ext = safe_name[dot_idx:].lower() if dot_idx != -1 else ""
    if ext not in ALLOWED_UPLOAD_EXTENSIONS:
        raise BusinessError(f"不支持的文件类型：{ext or '未知'}", code=400)

    body_bytes = await request.body()
    if not body_bytes:
        raise BusinessError("上传文件不能为空", code=400)
    if len(body_bytes) > max_bytes:
        raise BusinessError(f"单个文件大小不能超过 {max_size_mb} MB", code=400)

    content_type = (
        request.headers.get("Content-Type") or "application/octet-stream"
    ).split(";")[0].strip()

    # 4. 上传至 MinIO（自动按 FILE_EXPIRE_DAYS 生命周期到期删除；本地无 MinIO 时自动降级本地 TTL 存储）
    file_id = str(generate_uuid7())
    object_key = f"uploads/{workspace_id}/{workflow_id}/{file_id}_{safe_name}"
    storage_backend = await workflow_file_storage.upload_file(
        object_key=object_key,
        content=body_bytes,
        content_type=content_type,
    )
    expires_at = (
        datetime.datetime.now(datetime.UTC)
        + datetime.timedelta(days=max(1, settings.FILE_EXPIRE_DAYS))
    ).isoformat()

    return ok(
        {
            "file_id": file_id,
            "filename": safe_name,
            "content_type": content_type,
            "size": len(body_bytes),
            "object_key": object_key,
            "storage": storage_backend,
            "expires_at": expires_at,
        }
    )


def _validate_callback_url(callback_url: str | None) -> str | None:
    """
    校验并清洗 async 模式的 Webhook 回调地址（仅允许 http:// 或 https:// 协议）。

    参数:
        callback_url: 调用方传入的原始回调地址

    返回:
        去除首尾空白后的合法 URL，未传或空白时返回 None
    """
    if callback_url is None:
        return None
    cleaned = callback_url.strip()
    if not cleaned:
        return None
    if not cleaned.startswith(("http://", "https://")):
        raise BusinessError("callback_url 必须以 http:// 或 https:// 开头", code=400)
    return cleaned


@router.post("/{workflow_id}/run")
async def run_workflow(
    workflow_id: uuid.UUID,
    body: WorkflowRunRequest,
    request: Request,
):
    """
    触发工作流执行（同时支持登录态 JWT 与开放 API Key 鉴权），通过 `response_mode` 支持 3 种模式：
    1. `streaming`（默认）：返回 W3C SSE 实时事件流；
    2. `blocking`：非流式同步等待，直接返回最终 JSON（带最大 120s 超时上限，零 SSE 内存开销）；
    3. `async`：写入 queued 记录并投递 RabbitMQ，立刻返回 run_id 与轮询地址，支持 Webhook 回调。
    同时支持可选幂等键（body.idempotency_key 或 Header `Idempotency-Key`）防重复提交。
    """
    # 0. 双鉴权解析（API Key 或 JWT）+ 校验可选 callback_url
    workspace_id, end_user_id, is_api_key = await _resolve_run_auth(
        workflow_id, request
    )
    callback_url = _validate_callback_url(body.callback_url)
    callback_secret = (body.callback_secret or "").strip() or None
    idempotency_key = (
        (body.idempotency_key or "").strip()
        or (request.headers.get("Idempotency-Key") or "").strip()
        or None
    )

    # 1. 用路由短连接先校验空间归属与 DSL（失败直接返回 JSON 400/404，不占幂等键也不开启 SSE）
    dsl, version_id = await service.prepare_workflow_run(
        workspace_id=workspace_id, workflow_id=workflow_id, body=body
    )

    # 对话 ID 未传时由系统自动生成 UUID7（并在响应 / run_started 事件中回传给前端供多轮复用）
    run_id = generate_uuid7()
    conversation_id = (body.conversation_id or "").strip() or str(generate_uuid7())
    trigger_type = "api" if is_api_key else body.mode

    # 1.5 可选幂等键防重（Redis SET NX EX 原子抢占）
    if idempotency_key:
        acquired_idem, existing_run_id = await cache.acquire_workflow_idempotency_key(
            str(workspace_id),
            str(workflow_id),
            idempotency_key,
            str(run_id),
        )
        if not acquired_idem:
            try:
                existing = await service.get_workflow_run_detail(
                    workspace_id=workspace_id,
                    workflow_id=workflow_id,
                    run_id=uuid.UUID(existing_run_id),
                )
            except BusinessError as exc:
                raise BusinessError(
                    f"相同 idempotency_key 已触发执行（run_id={existing_run_id}），请勿重复提交",
                    code=409,
                ) from exc

            if body.response_mode == "async":
                return ok(
                    {
                        "run_id": existing_run_id,
                        "conversation_id": existing.conversation_id,
                        "status": existing.status,
                        "poll_url": f"/api/workflows/{workflow_id}/runs/{existing_run_id}",
                        "idempotent_hit": True,
                    }
                )
            if body.response_mode == "blocking":
                if existing.status in (
                    "succeeded",
                    "failed",
                    "waiting_human",
                    "cancelled",
                    "expired",
                ):
                    return ok(
                        {
                            "run_id": str(existing.id),
                            "conversation_id": existing.conversation_id,
                            "status": existing.status,
                            "outputs": existing.outputs,
                            "interrupt_payload": existing.interrupt_payload,
                            "error_message": existing.error_message,
                            "total_steps": existing.total_steps,
                            "total_tokens_in": existing.total_tokens_in,
                            "total_tokens_out": existing.total_tokens_out,
                            "total_cost_usd": str(existing.total_cost_usd),
                            "duration_ms": existing.duration_ms,
                            "idempotent_hit": True,
                        }
                    )
                raise BusinessError(
                    f"相同 idempotency_key 的任务正在执行中（run_id={existing_run_id}），"
                    f"请通过 GET /api/workflows/{workflow_id}/runs/{existing_run_id} 查询进度",
                    code=409,
                )
            raise BusinessError(
                f"相同 idempotency_key 已触发执行（run_id={existing_run_id}），流式模式不支持中途重放",
                code=409,
            )

    async def _rollback_idempotency() -> None:
        if idempotency_key:
            await cache.release_workflow_idempotency_key(
                str(workspace_id), str(workflow_id), idempotency_key, str(run_id)
            )

    # ---- 分支 A：async 异步模式（投递 RabbitMQ 持久化队列，立刻返回 run_id）----
    if body.response_mode == "async":
        try:
            await create_run_record(
                run_id=run_id,
                workspace_id=workspace_id,
                workflow_id=workflow_id,
                version_id=version_id,
                inputs=body.inputs,
                trigger_type=trigger_type,
                end_user_id=end_user_id,
                conversation_id=conversation_id,
                status="queued",
            )
        except Exception:
            await _rollback_idempotency()
            raise

        job = WorkflowAsyncJob(
            run_id=str(run_id),
            workspace_id=str(workspace_id),
            workflow_id=str(workflow_id),
            version_id=str(version_id) if version_id else None,
            mode=body.mode,
            inputs=body.inputs,
            conversation_id=conversation_id,
            conversation_variables=body.conversation_variables,
            callback_url=callback_url,
            callback_secret=callback_secret,
        )
        try:
            await workflow_rabbitmq.publish(job)
        except Exception:
            # 入队失败时补偿：释放幂等键并将 DB 中刚创建的 queued 记录置为 failed，避免产生永久排队孤儿记录
            await _rollback_idempotency()
            await mark_run_failed(run_id, "异步任务队列（RabbitMQ）投递失败")
            raise

        return ok(
            {
                "run_id": str(run_id),
                "conversation_id": conversation_id,
                "status": "queued",
                "poll_url": f"/api/workflows/{workflow_id}/runs/{run_id}",
                "idempotent_hit": False,
            }
        )

    # ---- 分支 B / C 公共前置：抢占单工作流 Redis 并发槽位（最多同时 3 个）----
    acquired = await workflow_limiter.acquire(
        str(workspace_id), str(workflow_id), str(run_id)
    )
    if not acquired:
        await _rollback_idempotency()
        raise BusinessError(
            "该工作流并发已达上限（最多同时运行 3 个），请稍后重试", code=429
        )

    # 独立短事务写入 workflow_runs 初始记录（若建记录失败，立刻释放刚占的槽位与幂等键防泄露）
    try:
        await create_run_record(
            run_id=run_id,
            workspace_id=workspace_id,
            workflow_id=workflow_id,
            version_id=version_id,
            inputs=body.inputs,
            trigger_type=trigger_type,
            end_user_id=end_user_id,
            conversation_id=conversation_id,
            status="running",
        )
    except Exception:
        await workflow_limiter.release(
            str(workspace_id), str(workflow_id), str(run_id)
        )
        await _rollback_idempotency()
        raise

    # ---- 分支 B：blocking 非流式同步等待模式（复用同一套 runner，sse=None 零流式内存开销）----
    if body.response_mode == "blocking":
        timeout_sec = min(
            body.timeout_seconds or settings.WORKFLOW_BLOCKING_TIMEOUT_SECONDS,
            settings.WORKFLOW_BLOCKING_TIMEOUT_SECONDS,
        )
        task = asyncio.create_task(
            execute_workflow_run(
                run_id=run_id,
                workspace_id=workspace_id,
                workflow_id=workflow_id,
                dsl=dsl,
                inputs=body.inputs,
                sse=None,
                conversation_id=conversation_id,
                conversation_variables=body.conversation_variables,
            )
        )
        register_active_task(run_id, task)
        try:
            # asyncio.wait_for 超时后会自动向 task 发送 CancelledError，
            # 触发 runner 内部回写 cancelled 状态并在 finally 释放并发槽位
            result = await asyncio.wait_for(task, timeout=timeout_sec)
        except TimeoutError as exc:
            # 等待 task 完成清理（忽略 CancelledError），确保槽位释放与落库完成后再返回 408
            try:
                await task
            except asyncio.CancelledError:
                pass
            raise BusinessError(
                f"工作流执行超过阻塞等待上限（{timeout_sec}s），"
                "建议耗时较长的任务改用 response_mode='async' 异步模式",
                code=408,
            ) from exc

        return ok({**result, "idempotent_hit": False})

    # ---- 分支 C：streaming SSE 流式模式（现有实现保持不变）----
    sse = SSEStream()
    task = asyncio.create_task(
        execute_workflow_run(
            run_id=run_id,
            workspace_id=workspace_id,
            workflow_id=workflow_id,
            dsl=dsl,
            inputs=body.inputs,
            sse=sse,
            conversation_id=conversation_id,
            conversation_variables=body.conversation_variables,
        )
    )
    register_active_task(run_id, task)

    # 包装 SSE 生成器：debug 模式下若前端断开连接，立刻取消后台任务释放资源
    async def event_generator():
        try:
            async for chunk in sse.stream():
                if not is_api_key and body.mode == "debug" and await request.is_disconnected():
                    task.cancel()
                    break
                yield chunk
        except asyncio.CancelledError:
            if not is_api_key and body.mode == "debug":
                task.cancel()
            raise

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/{workflow_id}/runs/{run_id}/resume")
async def resume_workflow_run(
    workflow_id: uuid.UUID,
    run_id: uuid.UUID,
    body: WorkflowResumeRequest,
    request: Request,
    ctx: Annotated[WorkspaceContext, Depends(get_current_workspace)],
):
    """提交人工审批决策，从 PostgreSQL Checkpointer 断点恢复执行，返回串行 SSE 事件流"""
    # 1. 校验权限、waiting_human 状态与 24h 过期限制
    dsl = await service.prepare_workflow_resume(
        workspace_id=ctx.workspace_id,
        workflow_id=workflow_id,
        run_id=run_id,
        draft_graph=body.draft_graph,
    )

    # 2. 重新申请单工作流并发槽位（挂起时已释放，恢复时重新占位）
    acquired = await workflow_limiter.acquire(
        str(ctx.workspace_id), str(workflow_id), str(run_id)
    )
    if not acquired:
        raise BusinessError(
            "该工作流并发已达上限（最多同时运行 3 个），请稍后重试", code=429
        )

    # 3. 传入 Command(resume=...) 恢复后台执行
    sse = SSEStream()
    task = asyncio.create_task(
        execute_workflow_run(
            run_id=run_id,
            workspace_id=ctx.workspace_id,
            workflow_id=workflow_id,
            dsl=dsl,
            inputs={},
            sse=sse,
            resume_value={
                "approved": body.approved,
                "comment": body.comment,
                "form_data": body.form_data,
            },
        )
    )

    async def event_generator():
        try:
            async for chunk in sse.stream():
                if await request.is_disconnected():
                    task.cancel()
                    break
                yield chunk
        except asyncio.CancelledError:
            task.cancel()
            raise

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/{workflow_id}/runs/{run_id}/retry")
async def retry_workflow_run(
    workflow_id: uuid.UUID,
    run_id: uuid.UUID,
    request: Request,
    ctx: Annotated[WorkspaceContext, Depends(get_current_workspace)],
    body: WorkflowRetryRequest | None = None,
):
    """从失败节点断点续跑（复用同一 thread_id，不重复执行已成功的上游节点），返回 SSE"""
    dsl = await service.prepare_workflow_retry(
        workspace_id=ctx.workspace_id,
        workflow_id=workflow_id,
        run_id=run_id,
        draft_graph=body.draft_graph if body else None,
    )

    acquired = await workflow_limiter.acquire(
        str(ctx.workspace_id), str(workflow_id), str(run_id)
    )
    if not acquired:
        raise BusinessError(
            "该工作流并发已达上限（最多同时运行 3 个），请稍后重试", code=429
        )

    sse = SSEStream()
    task = asyncio.create_task(
        execute_workflow_run(
            run_id=run_id,
            workspace_id=ctx.workspace_id,
            workflow_id=workflow_id,
            dsl=dsl,
            inputs={},
            sse=sse,
            is_retry=True,
        )
    )
    register_active_task(run_id, task)

    async def event_generator():
        try:
            async for chunk in sse.stream():
                if await request.is_disconnected():
                    task.cancel()
                    break
                yield chunk
        except asyncio.CancelledError:
            task.cancel()
            raise

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/{workflow_id}/runs/{run_id}/cancel")
async def cancel_workflow_run(
    workflow_id: uuid.UUID,
    run_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    ctx: Annotated[WorkspaceContext, Depends(get_current_workspace)],
):
    """取消正在运行或挂起中的工作流实例，并释放并发槽位"""
    await service.cancel_workflow_run(
        db, workspace_id=ctx.workspace_id, workflow_id=workflow_id, run_id=run_id
    )
    cancel_active_task(run_id)
    await workflow_limiter.release(str(ctx.workspace_id), str(workflow_id), str(run_id))
    return ok(None, message="已取消运行")


@router.post("/{workflow_id}/publish")
async def publish_workflow(
    workflow_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    ctx: Annotated[WorkspaceContext, Depends(get_current_workspace)],
    body: WorkflowPublishRequest | None = None,
):
    """校验当前草稿并冻结发布为不可变版本（v1, v2, ...）"""
    result = await service.publish_workflow(
        db,
        workspace_id=ctx.workspace_id,
        workflow_id=workflow_id,
        user_id=ctx.user.id,
        body=body,
    )
    return ok(result.model_dump(mode="json"))


@router.post("/{workflow_id}/runs/{run_id}/feedback")
async def submit_run_feedback(
    workflow_id: uuid.UUID,
    run_id: uuid.UUID,
    body: WorkflowRunFeedbackRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    ctx: Annotated[WorkspaceContext, Depends(get_current_workspace)],
):
    """提交单次运行的用户满意 / 不满意反馈"""
    await service.submit_run_feedback(
        db,
        workspace_id=ctx.workspace_id,
        workflow_id=workflow_id,
        run_id=run_id,
        body=body,
    )
    return ok(None, message="反馈已记录")


@router.get("/{workflow_id}/metrics")
async def get_workflow_metrics(
    workflow_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    ctx: Annotated[WorkspaceContext, Depends(get_current_workspace)],
    time_range: Literal["today", "7d", "30d"] | None = Query(default="7d", alias="range"),
    start_date: datetime.date | None = None,
    end_date: datetime.date | None = None,
):
    """查询工作流 5 大监控指标大盘（支持 today / 7d / 30d 或 <=30 天自定义区间）"""
    result = await service.get_workflow_metrics(
        db,
        workspace_id=ctx.workspace_id,
        workflow_id=workflow_id,
        time_range=time_range,
        start_date=start_date,
        end_date=end_date,
    )
    return ok(result.model_dump(mode="json"))


@router.post("/{workflow_id}/triggers")
async def create_workflow_trigger(
    workflow_id: uuid.UUID,
    body: WorkflowTriggerCreateRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    ctx: Annotated[WorkspaceContext, Depends(get_current_workspace)],
):
    """为工作流创建外部触发器（如 Webhook，仅首次返回明文密钥）"""
    result = await service.create_workflow_trigger(
        db, workspace_id=ctx.workspace_id, workflow_id=workflow_id, body=body
    )
    return ok(result.model_dump(mode="json"))


@router.get("/{workflow_id}/triggers")
async def list_workflow_triggers(
    workflow_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    ctx: Annotated[WorkspaceContext, Depends(get_current_workspace)],
):
    """查询指定工作流的外部触发器列表"""
    items = await service.list_workflow_triggers(
        db, workspace_id=ctx.workspace_id, workflow_id=workflow_id
    )
    return ok([item.model_dump(mode="json") for item in items])


@router.patch("/{workflow_id}/triggers/{trigger_id}")
async def update_workflow_trigger(
    workflow_id: uuid.UUID,
    trigger_id: uuid.UUID,
    body: WorkflowTriggerUpdateRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    ctx: Annotated[WorkspaceContext, Depends(get_current_workspace)],
):
    """启用或停用指定外部触发器"""
    result = await service.update_workflow_trigger(
        db,
        workspace_id=ctx.workspace_id,
        workflow_id=workflow_id,
        trigger_id=trigger_id,
        body=body,
    )
    return ok(result.model_dump(mode="json"))


@router.delete("/{workflow_id}/triggers/{trigger_id}")
async def delete_workflow_trigger(
    workflow_id: uuid.UUID,
    trigger_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    ctx: Annotated[WorkspaceContext, Depends(get_current_workspace)],
):
    """删除指定外部触发器"""
    await service.delete_workflow_trigger(
        db,
        workspace_id=ctx.workspace_id,
        workflow_id=workflow_id,
        trigger_id=trigger_id,
    )
    return ok(None, message="触发器已删除")


@hooks_router.post("/{trigger_id}")
async def trigger_workflow_by_webhook(
    trigger_id: uuid.UUID,
    request: Request,
):
    """
    公开 Webhook 外部触发入口（验签 -> 写入 queued 记录 -> 投递 RabbitMQ 持久化队列 -> 立刻返回 run_id）。
    与 API `async` 模式及 Cron 定时触发统一复用同一套 RabbitMQ 异步执行底座。
    """
    raw_body = await request.body()
    try:
        payload = await request.json() if raw_body else {}
    except Exception:
        payload = {}
    inputs = payload if isinstance(payload, dict) else {"payload": payload}

    workspace_id, workflow_id, version_id, _dsl = (
        await service.verify_and_prepare_webhook(
            trigger_id=trigger_id,
            raw_body=raw_body,
            provided_secret=request.headers.get("X-Webhook-Secret"),
            provided_signature=request.headers.get("X-Webhook-Signature"),
        )
    )

    # 创建 queued 运行记录并投递 RabbitMQ 持久化队列（投递失败补偿置为 failed 并返回 503）
    run_id = generate_uuid7()
    run_mode = "published" if version_id is not None else "debug"
    await create_run_record(
        run_id=run_id,
        workspace_id=workspace_id,
        workflow_id=workflow_id,
        version_id=version_id,
        inputs=inputs,
        trigger_type="webhook",
        end_user_id=f"webhook:{trigger_id}",
        status="queued",
    )
    job = WorkflowAsyncJob(
        run_id=str(run_id),
        workspace_id=str(workspace_id),
        workflow_id=str(workflow_id),
        version_id=str(version_id) if version_id else None,
        mode=run_mode,
        inputs=inputs,
    )
    try:
        await workflow_rabbitmq.publish(job)
    except Exception:
        await mark_run_failed(run_id, "Webhook 任务投递 RabbitMQ 失败")
        raise

    return ok(
        {
            "run_id": str(run_id),
            "status": "queued",
            "poll_url": f"/api/workflows/{workflow_id}/runs/{run_id}",
        }
    )
