"""
工作空间管理与邀请模块纯业务逻辑层
"""

import datetime
import secrets
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.response import BusinessError
from app.extensions import cache
from app.models.account import User
from app.models.workspace import Workspace, WorkspaceInvitation, WorkspaceMember
from app.modules.auth.schemas import WorkspaceSummary
from app.modules.auth.service import build_user_info, hash_invite_token
from app.modules.workspace.schemas import (
    InvitationCreateRequest,
    InvitationCreateResult,
    InvitationPreviewResult,
    PendingInvitationItem,
    WorkspaceCreateRequest,
    WorkspaceListResult,
    WorkspaceMemberItem,
)

# 邀请链接有效期：7 天
INVITATION_TTL_DAYS = 7


async def list_my_workspaces(db: AsyncSession, user: User) -> WorkspaceListResult:
    """
    获取当前用户所属的全部工作空间列表与最近活跃空间 ID。

    参数:
        db: 异步数据库会话
        user: 当前登录用户 ORM 对象

    返回:
        WorkspaceListResult 对象
    """
    user_info = await build_user_info(db, user)
    return WorkspaceListResult(
        currentWorkspaceId=user_info.currentWorkspaceId,
        items=user_info.workspaces,
    )


async def create_workspace(
    db: AsyncSession, user: User, body: WorkspaceCreateRequest
) -> WorkspaceSummary:
    """
    创建一个新的团队工作空间，自动将创建者写入 owner 成员关系并切换为当前活跃空间。

    参数:
        db: 异步数据库会话
        user: 当前登录用户 ORM 对象
        body: 创建请求（名称与描述）

    返回:
        新建工作空间的 WorkspaceSummary 摘要
    """
    ws = Workspace(
        name=body.name.strip(),
        description=body.description,
        owner_id=user.id,
        is_default=False,
    )
    db.add(ws)
    await db.flush()

    db.add(
        WorkspaceMember(
            workspace_id=ws.id,
            user_id=user.id,
            role="owner",
        )
    )
    user.last_workspace_id = ws.id
    await db.commit()

    await cache.set_workspace_member_role(str(ws.id), str(user.id), "owner")
    return WorkspaceSummary(
        id=str(ws.id),
        name=ws.name,
        role="owner",
        isDefault=ws.is_default,
    )


async def switch_workspace(
    db: AsyncSession, user: User, workspace_id: uuid.UUID
) -> WorkspaceSummary:
    """
    切换当前用户的活跃工作空间，并持久化到 users.last_workspace_id（跨设备记住最近一次空间）。

    参数:
        db: 异步数据库会话
        user: 当前登录用户 ORM 对象
        workspace_id: 目标空间 UUID

    返回:
        切换后的目标空间 WorkspaceSummary
    """
    # 强校验成员关系，防止用户切换到自己不属于的空间
    stmt = (
        select(Workspace, WorkspaceMember.role)
        .join(WorkspaceMember, Workspace.id == WorkspaceMember.workspace_id)
        .where(
            Workspace.id == workspace_id,
            WorkspaceMember.user_id == user.id,
        )
    )
    row = (await db.execute(stmt)).one_or_none()
    if row is None:
        raise BusinessError("无权切换到该工作空间", code=403)

    ws, role = row
    user.last_workspace_id = ws.id
    await db.commit()

    return WorkspaceSummary(
        id=str(ws.id),
        name=ws.name,
        role=role,
        isDefault=ws.is_default,
    )


async def list_workspace_members(
    db: AsyncSession, workspace_id: uuid.UUID
) -> list[WorkspaceMemberItem]:
    """
    查询指定工作空间的全部成员列表（命中联合唯一索引 uix_workspace_member 最左前缀）。

    参数:
        db: 异步数据库会话
        workspace_id: 目标工作空间 ID

    返回:
        WorkspaceMemberItem 列表
    """
    stmt = (
        select(WorkspaceMember, User)
        .join(User, WorkspaceMember.user_id == User.id)
        .where(WorkspaceMember.workspace_id == workspace_id)
        .order_by(WorkspaceMember.id.asc())
    )
    rows = (await db.execute(stmt)).all()
    return [
        WorkspaceMemberItem(
            userId=str(u.id),
            email=u.email,
            name=u.name,
            role=m.role,
            joinedAt=m.created_at,
        )
        for m, u in rows
    ]


async def create_invitation(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    inviter_id: uuid.UUID,
    body: InvitationCreateRequest,
) -> InvitationCreateResult:
    """
    工作空间管理员向指定邮箱发起加入邀请（仅存 token 的 SHA-256 哈希，不落库明文）。

    参数:
        db: 异步数据库会话
        workspace_id: 目标空间 ID
        inviter_id: 发起邀请的管理员用户 ID
        body: 被邀请邮箱与角色

    返回:
        InvitationCreateResult（含一次性明文 inviteToken 供复制链接，及对方是否已注册标记）
    """
    normalized_email = str(body.email).strip().lower()

    # 检查对方邮箱是否已注册，若已注册且已是本空间成员则拒绝重复邀请
    target_user = (
        await db.execute(select(User).where(User.email == normalized_email))
    ).scalar_one_or_none()
    if target_user is not None:
        existing_member = (
            await db.execute(
                select(WorkspaceMember.id).where(
                    WorkspaceMember.workspace_id == workspace_id,
                    WorkspaceMember.user_id == target_user.id,
                )
            )
        ).scalar_one_or_none()
        if existing_member is not None:
            raise BusinessError("该用户已经是当前工作空间成员", code=400)

    # 生成 256 位加密安全随机令牌，数据库仅保存其 SHA-256 哈希
    raw_token = secrets.token_urlsafe(32)
    expires_at = datetime.datetime.now(datetime.UTC) + datetime.timedelta(
        days=INVITATION_TTL_DAYS
    )
    invitation = WorkspaceInvitation(
        workspace_id=workspace_id,
        email=normalized_email,
        role=body.role,
        inviter_id=inviter_id,
        token_hash=hash_invite_token(raw_token),
        status="pending",
        expires_at=expires_at,
    )
    db.add(invitation)
    await db.commit()
    await db.refresh(invitation)

    return InvitationCreateResult(
        id=str(invitation.id),
        workspaceId=str(workspace_id),
        email=normalized_email,
        role=invitation.role,
        inviteToken=raw_token,
        expiresAt=expires_at,
        isRegistered=target_user is not None,
    )


async def list_my_pending_invitations(
    db: AsyncSession, user: User
) -> list[PendingInvitationItem]:
    """
    查询发给当前登录用户邮箱的所有待接受、未过期邀请（供已注册用户登录后一键接受）。

    参数:
        db: 异步数据库会话
        user: 当前登录用户 ORM 对象

    返回:
        PendingInvitationItem 列表
    """
    now = datetime.datetime.now(datetime.UTC)
    stmt = (
        select(WorkspaceInvitation, Workspace.name, User.email)
        .join(Workspace, WorkspaceInvitation.workspace_id == Workspace.id)
        .join(User, WorkspaceInvitation.inviter_id == User.id)
        .where(
            WorkspaceInvitation.email == user.email.lower(),
            WorkspaceInvitation.status == "pending",
            WorkspaceInvitation.expires_at > now,
        )
        .order_by(WorkspaceInvitation.id.desc())
    )
    rows = (await db.execute(stmt)).all()
    return [
        PendingInvitationItem(
            id=str(inv.id),
            workspaceId=str(inv.workspace_id),
            workspaceName=ws_name,
            role=inv.role,
            inviterEmail=inviter_email,
            expiresAt=inv.expires_at,
        )
        for inv, ws_name, inviter_email in rows
    ]


async def _accept_invitation_entity(
    db: AsyncSession, user: User, invitation: WorkspaceInvitation | None
) -> WorkspaceSummary:
    """内部复用：校验邀请有效性、写入成员表、更新 last_workspace_id 并刷新 Redis 缓存"""
    now = datetime.datetime.now(datetime.UTC)
    if invitation is None or invitation.status != "pending":
        raise BusinessError("邀请不存在或已失效", code=404)
    if invitation.expires_at <= now:
        invitation.status = "expired"
        await db.commit()
        raise BusinessError("邀请已过期", code=400)
    if invitation.email.strip().lower() != user.email.strip().lower():
        raise BusinessError("该邀请不属于当前登录邮箱", code=403)

    # 幂等保护：若用户已是成员，直接标记邀请为已接受即可
    existing_member = (
        await db.execute(
            select(WorkspaceMember).where(
                WorkspaceMember.workspace_id == invitation.workspace_id,
                WorkspaceMember.user_id == user.id,
            )
        )
    ).scalar_one_or_none()
    if existing_member is None:
        db.add(
            WorkspaceMember(
                workspace_id=invitation.workspace_id,
                user_id=user.id,
                role=invitation.role,
            )
        )
        final_role = invitation.role
    else:
        final_role = existing_member.role

    invitation.status = "accepted"
    user.last_workspace_id = invitation.workspace_id
    await db.commit()

    ws = await db.get(Workspace, invitation.workspace_id)
    if ws is None:
        raise BusinessError("目标工作空间不存在", code=404)

    await cache.set_workspace_member_role(str(ws.id), str(user.id), final_role)
    return WorkspaceSummary(
        id=str(ws.id),
        name=ws.name,
        role=final_role,
        isDefault=ws.is_default,
    )


async def accept_invitation_by_id(
    db: AsyncSession, user: User, invitation_id: uuid.UUID
) -> WorkspaceSummary:
    """已注册用户按邀请 ID 点击接受邀请"""
    invitation = await db.get(WorkspaceInvitation, invitation_id)
    return await _accept_invitation_entity(db, user, invitation)


async def accept_invitation_by_token(
    db: AsyncSession, user: User, raw_token: str
) -> WorkspaceSummary:
    """已注册用户通过邀请链接 token 接受邀请"""
    stmt = select(WorkspaceInvitation).where(
        WorkspaceInvitation.token_hash == hash_invite_token(raw_token)
    )
    invitation = (await db.execute(stmt)).scalar_one_or_none()
    return await _accept_invitation_entity(db, user, invitation)


async def preview_invitation(
    db: AsyncSession, raw_token: str
) -> InvitationPreviewResult:
    """
    预览邀请链接（无需登录）：返回空间名、被邀请邮箱及是否已注册，
    供前端决定引导用户去“登录并接受”还是“注册并自动加入”。

    参数:
        db: 异步数据库会话
        raw_token: URL 中携带的明文邀请令牌

    返回:
        InvitationPreviewResult 对象
    """
    now = datetime.datetime.now(datetime.UTC)
    stmt = (
        select(WorkspaceInvitation, Workspace.name)
        .join(Workspace, WorkspaceInvitation.workspace_id == Workspace.id)
        .where(
            WorkspaceInvitation.token_hash == hash_invite_token(raw_token),
            WorkspaceInvitation.status == "pending",
        )
    )
    row = (await db.execute(stmt)).one_or_none()
    if row is None:
        raise BusinessError("邀请链接无效或已被使用", code=404)

    inv, ws_name = row
    if inv.expires_at <= now:
        raise BusinessError("邀请链接已过期", code=400)

    existing_user = (
        await db.execute(select(User.id).where(User.email == inv.email.lower()))
    ).scalar_one_or_none()

    return InvitationPreviewResult(
        workspaceName=ws_name,
        email=inv.email,
        role=inv.role,
        isRegistered=existing_user is not None,
        expiresAt=inv.expires_at,
    )
