"""
工作空间管理与邀请模块路由定义
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import (
    WorkspaceContext,
    get_current_user,
    get_current_workspace,
    require_workspace_admin,
)
from app.core.response import ok
from app.extensions.database import get_db
from app.models.account import User
from app.modules.workspace import service
from app.modules.workspace.schemas import (
    AcceptByTokenRequest,
    InvitationCreateRequest,
    WorkspaceCreateRequest,
    WorkspaceSwitchRequest,
)

router = APIRouter(prefix="/workspaces", tags=["workspace"])


@router.get("")
async def list_workspaces(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """获取当前用户所属的全部工作空间列表与最近活跃空间 ID"""
    result = await service.list_my_workspaces(db, current_user)
    return ok(result.model_dump(mode="json"))


@router.post("")
async def create_workspace(
    body: WorkspaceCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """创建新工作空间并自动切换为当前活跃空间"""
    result = await service.create_workspace(db, current_user, body)
    return ok(result.model_dump(mode="json"))


@router.post("/switch")
async def switch_workspace(
    body: WorkspaceSwitchRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """切换当前工作空间并持久化到 users.last_workspace_id"""
    result = await service.switch_workspace(db, current_user, body.workspaceId)
    return ok(result.model_dump(mode="json"))


@router.get("/members")
async def list_members(
    ctx: Annotated[WorkspaceContext, Depends(get_current_workspace)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """获取当前工作空间（由 X-Way2ai-Workspace-Id 指定）的成员列表"""
    members = await service.list_workspace_members(db, ctx.workspace_id)
    return ok([m.model_dump(mode="json") for m in members])


@router.post("/invitations")
async def create_invitation(
    body: InvitationCreateRequest,
    # 防线 2：仅 owner / admin 角色可发起邀请，普通成员调用直接 403
    ctx: Annotated[WorkspaceContext, Depends(require_workspace_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """管理员向指定邮箱发送加入当前工作空间的邀请"""
    result = await service.create_invitation(
        db,
        workspace_id=ctx.workspace_id,
        inviter_id=ctx.user.id,
        body=body,
    )
    return ok(result.model_dump(mode="json"))


@router.get("/invitations/pending")
async def list_pending_invitations(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """获取发给当前登录用户的待接受邀请列表"""
    items = await service.list_my_pending_invitations(db, current_user)
    return ok([item.model_dump(mode="json") for item in items])


@router.get("/invitations/preview")
async def preview_invitation(
    token: Annotated[str, Query(min_length=1)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """预览邀请链接信息（免登录，用于前端判断引导登录还是注册）"""
    result = await service.preview_invitation(db, token)
    return ok(result.model_dump(mode="json"))


@router.post("/invitations/accept-by-token")
async def accept_invitation_by_token(
    body: AcceptByTokenRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """已注册用户通过邀请链接 token 接受邀请"""
    result = await service.accept_invitation_by_token(
        db, current_user, body.inviteToken
    )
    return ok(result.model_dump(mode="json"))


@router.post("/invitations/{invitation_id}/accept")
async def accept_invitation(
    invitation_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """已注册用户点击接受待处理邀请"""
    result = await service.accept_invitation_by_id(db, current_user, invitation_id)
    return ok(result.model_dump(mode="json"))
