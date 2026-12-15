import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user
from app.core.response import ok
from app.extensions.database import get_db
from app.models.account import User
from app.modules.workflow import service
from app.modules.workflow.schemas import WorkflowCreateRequest, WorkflowUpdateRequest

# 统一路由前缀 /workflows，加上 main.py 的 /api 后完整路径为 /api/workflows
router = APIRouter(prefix="/workflows", tags=["workflow"])


@router.post("")
async def create_workflow(
    body: WorkflowCreateRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    # 依赖注入自动校验 JWT 并拿到当前用户；Phase 1 暂用 current_user.id 作为 team_id
    current_user: Annotated[User, Depends(get_current_user)],
):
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
    result = await service.list_workflows(db, team_id=current_user.id)
    return ok(result.model_dump(mode="json"))


# 路径参数 {workflow_id} 配合类型注解 uuid.UUID，FastAPI 自动校验 UUID 合法性
@router.get("/{workflow_id}")
async def get_workflow(
    workflow_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
):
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
    await service.delete_workflow(db, team_id=current_user.id, workflow_id=workflow_id)
    return ok(None, message="删除成功")
