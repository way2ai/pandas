import asyncio
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user
from app.core.response import ok
from app.extensions.database import get_db
from app.models.account import User
from app.modules.workflow import service
from app.modules.workflow.engine.runner import create_run_record, execute_workflow_run
from app.modules.workflow.engine.sse import SSEStream
from app.modules.workflow.schemas import (
    WorkflowCreateRequest,
    WorkflowRunRequest,
    WorkflowUpdateRequest,
    WorkflowValidateRequest,
)

# 统一路由前缀 /workflows，加上 main.py 的 /api 后完整路径为 /api/workflows
router = APIRouter(prefix="/workflows", tags=["workflow"])


@router.post("")
async def create_workflow(
    body: WorkflowCreateRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    # 依赖注入自动校验 JWT 并拿到当前用户；Phase 1 暂用 current_user.id 作为 team_id
    current_user: Annotated[User, Depends(get_current_user)],
):
    """
    创建新工作流接口，自动初始化默认画布草稿。

    参数:
        body: 创建工作流请求体（名称与描述）
        db: 依赖注入的异步数据库会话
        current_user: 当前登录用户对象

    返回:
        统一成功响应字典，data 为新创建的工作流详情 JSON 字典
    """
    result = await service.create_workflow(
        db, team_id=current_user.id, owner_id=current_user.id, body=body
    )
    # 避坑要点！model_dump(mode="json") 会把 UUID 转成字符串、datetime 转成 ISO 字符串
    # 如果不加 mode="json"，普通 dict 里的 UUID/datetime 对象放进 JSONResponse 时可能序列化异常
    return ok(result.model_dump(mode="json"))


@router.get("")
async def list_workflows(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
):
    """
    获取当前团队下所有未归档工作流列表及配额使用情况接口。

    参数:
        db: 依赖注入的异步数据库会话
        current_user: 当前登录用户对象

    返回:
        统一成功响应字典，data 为包含 items、used、limit 的列表结果字典
    """
    result = await service.list_workflows(db, team_id=current_user.id)
    return ok(result.model_dump(mode="json"))


# 路径参数 {workflow_id} 配合类型注解 uuid.UUID，FastAPI 自动校验 UUID 合法性
@router.get("/{workflow_id}")
async def get_workflow(
    workflow_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
):
    """
    获取单个工作流详情接口（含完整画布草稿 draft_graph）。

    参数:
        workflow_id: 路径参数，目标工作流的 UUID
        db: 依赖注入的异步数据库会话
        current_user: 当前登录用户对象

    返回:
        统一成功响应字典，data 为工作流详情 JSON 字典
    """
    result = await service.get_workflow(
        db, team_id=current_user.id, workflow_id=workflow_id
    )
    return ok(result.model_dump(mode="json"))


@router.put("/{workflow_id}")
async def update_workflow(
    workflow_id: uuid.UUID,
    body: WorkflowUpdateRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
):
    """
    更新指定工作流的名称、描述或画布草稿接口。

    参数:
        workflow_id: 路径参数，目标工作流的 UUID
        body: 更新工作流请求体（仅传入需要修改的字段）
        db: 依赖注入的异步数据库会话
        current_user: 当前登录用户对象

    返回:
        统一成功响应字典，data 为更新后的工作流详情 JSON 字典
    """
    result = await service.update_workflow(
        db, team_id=current_user.id, workflow_id=workflow_id, body=body
    )
    return ok(result.model_dump(mode="json"))


@router.delete("/{workflow_id}")
async def delete_workflow(
    workflow_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
):
    """
    删除（软归档）指定工作流接口。

    参数:
        workflow_id: 路径参数，目标工作流的 UUID
        db: 依赖注入的异步数据库会话
        current_user: 当前登录用户对象

    返回:
        统一成功响应字典，data 为 None，message 为 "删除成功"
    """
    await service.delete_workflow(db, team_id=current_user.id, workflow_id=workflow_id)
    return ok(None, message="删除成功")


@router.post("/{workflow_id}/validate")
async def validate_workflow(
    workflow_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    body: WorkflowValidateRequest | None = None,
):
    """
    校验工作流

    参数:
        workflow_id:
        db:
        current_user:
        body:

    返回:
        统一成功响应字典，data 为校验结果
    """
    result = await service.validate_workflow(
        db, team_id=current_user.id, workflow_id=workflow_id, body=body
    )
    return ok(result.model_dump(mode="json"))


@router.get("/{workflow_id}/runs")
async def workflow_runs(
    workflow_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    # Query(...) 用于约束 URL 查询参数：limit 默认 10，服务端硬限制 1~20
    cursor: str | None = None,
    limit: int = Query(default=10, ge=1, le=20),
    status: str | None = None,
    session_id: str | None = None,
):
    result = await service.list_workflow_runs(
        db,
        team_id=current_user.id,
        workflow_id=workflow_id,
        cursor=cursor,
        limit=limit,
        status=status,
        session_id=session_id,
    )
    return ok(result.model_dump(mode="json"))


@router.get("/{workflow_id}/runs/{run_id}/trace")
async def get_workflow_run_trace(
    workflow_id: uuid.UUID,
    run_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
):
    result = await service.get_workflow_run_trace(
        db, team_id=current_user.id, workflow_id=workflow_id, run_id=run_id
    )
    return ok(result)


@router.post("/{workflow_id}/run")
async def run_workflow(
    workflow_id: uuid.UUID,
    body: WorkflowRunRequest,
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
):
    """触发工作流执行，返回串行 SSE 事件流"""
    # 1. 用路由短连接先校验权限和 DSL（失败直接返回 JSON 400/404，不开启 SSE）
    dsl = await service.prepare_workflow_run(
        team_id=current_user.id, workflow_id=workflow_id, body=body
    )

    # 2. 独立短事务写入 workflow_runs 初始记录
    run_id = await create_run_record(
        team_id=current_user.id,
        workflow_id=workflow_id,
        inputs=body.inputs,
        trigger_type=body.mode,
        end_user_id=str(current_user.id),
        session_id=body.session_id,
    )

    # 3. 创建串行 SSE 队列，并拉起后台协程执行 LangGraph（不阻塞当前路由返回）
    sse = SSEStream()
    task = asyncio.create_task(
        execute_workflow_run(
            run_id=run_id,
            team_id=current_user.id,
            workflow_id=workflow_id,
            dsl=dsl,
            inputs=body.inputs,
            sse=sse,
        )
    )

    # 4. 包装 SSE 生成器：debug 模式下若前端断开连接，立刻取消后台任务释放资源
    async def event_generator():
        try:
            async for chunk in sse.stream():
                # 路径 A：刚好收到一条事件（或 15s 心跳），主动查到前端已断开
                if body.mode == "debug" and await request.is_disconnected():
                    task.cancel()
                    break
                yield chunk
        except asyncio.CancelledError:
            # 路径 B：正卡在 sse.stream() 里等下一条消息时，Uvicorn 发现客户端断连/服务关机，
            # 直接从外部把 event_generator 协程取消了（根本走不到上面的 if）
            if body.mode == "debug":
                task.cancel()
            raise

    """
    event_generator: SSE 生成器函数，yield 每次从 SSEStream 队列取出的事件帧字符串。
    media_type="text/event-stream"：告诉浏览器这是标准 SSE 流。
    "Cache-Control": "no-cache"：禁止浏览器和代理缓存分片数据。
    "X-Accel-Buffering": "no"：Nginx 生产必加防坑头，禁止 Nginx 把输出攒满缓冲区再转发，保证前端能看到逐字“打字机”效果。
    """
    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
