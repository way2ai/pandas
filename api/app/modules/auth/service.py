"""
认证业务模块的纯业务逻辑封装：

登录/注册规则（API 和 Worker 都能调）
"""

import datetime
import hashlib

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import security
from app.core.response import BusinessError
from app.extensions import cache
from app.models.account import User
from app.models.workspace import Workspace, WorkspaceInvitation, WorkspaceMember
from app.modules.auth.schemas import (
    LoginRequest,
    LoginResult,
    UserInfo,
    WorkspaceSummary,
)


def hash_invite_token(raw_token: str) -> str:
    """
    对原始邀请令牌做 SHA-256 哈希，用于与数据库 workspace_invitations.token_hash 比对。

    参数:
        raw_token: 明文邀请令牌字符串

    返回:
        64 位十六进制 SHA-256 摘要字符串
    """
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


async def build_user_info(db: AsyncSession, user: User) -> UserInfo:
    """
    组装用户信息（含全部所属工作空间列表，并自动修正/解析当前活跃的 currentWorkspaceId）。

    参数:
        db: 异步数据库会话
        user: 当前用户 ORM 对象

    返回:
        包含 currentWorkspaceId 与 workspaces 列表的 UserInfo 对象
    """
    # 联表查询该用户加入的所有工作空间及对应角色（按空间创建时间/UUIDv7 升序）
    stmt = (
        select(Workspace, WorkspaceMember.role)
        .join(WorkspaceMember, Workspace.id == WorkspaceMember.workspace_id)
        .where(WorkspaceMember.user_id == user.id)
        .order_by(Workspace.id.asc())
    )
    rows = (await db.execute(stmt)).all()

    workspaces = [
        WorkspaceSummary(
            id=str(ws.id),
            name=ws.name,
            role=role,
            isDefault=ws.is_default,
        )
        for ws, role in rows
    ]

    valid_ids = {ws.id for ws, _ in rows}
    current_ws_id = user.last_workspace_id

    # 如果上次记住的空间已失效（比如被移出团队）或尚未设置，则自动回落到第一个可用空间并持久化
    if current_ws_id not in valid_ids:
        current_ws_id = rows[0][0].id if rows else None
        if user.last_workspace_id != current_ws_id:
            user.last_workspace_id = current_ws_id
            await db.commit()

    return UserInfo(
        id=str(user.id),
        email=user.email,
        name=user.name,
        currentWorkspaceId=str(current_ws_id) if current_ws_id else None,
        workspaces=workspaces,
    )


async def signin_user(db: AsyncSession, body: LoginRequest) -> LoginResult:
    """
    用户登录逻辑：
    1. 校验验证码
    2. 解密前端传来的密码
    3. 查询用户并校验密码
    4. 检查用户是否被禁用
    5. 签发仅含 user_id 的 JWT，并返回带工作空间上下文的 LoginResult

    参数:
        db: 异步数据库会话
        body: 包含邮箱、加密密码和验证码的登录请求对象

    返回:
        包含 JWT 访问令牌和用户（含工作空间列表）信息的 LoginResult 对象
    """
    if not await cache.verify_code(body.email, body.verifyCode):
        raise BusinessError("验证码错误或已过期")

    try:
        password = security.decrypt_password(body.password)
    except Exception as exc:
        raise BusinessError("密码解密失败，请重新登录") from exc

    stmt = select(User).where(User.email == body.email)
    result = await db.execute(stmt)
    existing_user = result.scalar_one_or_none()

    if not existing_user or not security.verify_password(
        password, existing_user.password_hash
    ):
        raise BusinessError("用户不存在/密码错误")

    if not existing_user.is_active:
        raise BusinessError("用户已被禁用")

    # JWT 只存 user_id，工作空间上下文通过前端请求头 X-Way2ai-Workspace-Id 传递
    token = security.create_access_token(subject=str(existing_user.id))
    user_info = await build_user_info(db, existing_user)
    return LoginResult(token=token, user=user_info)


async def signup_user(db: AsyncSession, body: LoginRequest) -> LoginResult:
    """
    用户注册逻辑（单事务闭环）：
    1. 检查邮箱是否已注册
    2. 创建用户账号
    3. 自动创建个人默认 Workspace 并写入 owner 成员关系
    4. 若携带有效 inviteToken（未注册用户通过邀请链接注册），自动加入被邀请空间并将
       last_workspace_id 指向被邀请空间，否则指向个人默认空间
    5. 签发 JWT 并返回 LoginResult

    参数:
        db: 异步数据库会话
        body: 包含注册邮箱、密码、验证码及可选 inviteToken 的请求对象

    返回:
        包含 JWT 访问令牌和新用户（含空间列表）信息的 LoginResult 对象
    """
    normalized_email = body.email.strip().lower()

    # 1. 校验邮箱验证码（与登录保持一致，一次性有效）
    if not await cache.verify_code(normalized_email, body.verifyCode):
        raise BusinessError("验证码错误或已过期")

    # 2. 用私钥解密前端 RSA 加密后的密码
    try:
        password = security.decrypt_password(body.password)
    except Exception as exc:
        raise BusinessError("密码解密失败，请重新输入") from exc

    if len(password) < 6:
        raise BusinessError("密码长度不能少于 6 位")

    # 3. 检查邮箱是否已注册
    stmt = select(User).where(User.email == normalized_email)
    existing_user = (await db.execute(stmt)).scalar_one_or_none()
    if existing_user:
        raise BusinessError("用户已存在")

    password_hash = security.hash_password(password)
    new_user = User(
        email=normalized_email,
        name=normalized_email.split("@")[0],
        password_hash=password_hash,
        is_active=True,
    )
    db.add(new_user)
    # flush() 在当前事务中先向数据库写入以拿到 new_user.id（UUIDv7），但暂不提交事务
    await db.flush()

    # 1. 创建个人默认空间（兜底：防止未来退出所有团队后变成无空间账号）
    default_ws = Workspace(
        name=f"{new_user.name} 的工作空间",
        owner_id=new_user.id,
        is_default=True,
    )
    db.add(default_ws)
    await db.flush()

    db.add(
        WorkspaceMember(
            workspace_id=default_ws.id,
            user_id=new_user.id,
            role="owner",
        )
    )
    active_workspace_id = default_ws.id

    # 2. 若通过邀请链接注册，校验并自动加入被邀请空间
    if body.inviteToken:
        now = datetime.datetime.now(datetime.UTC)
        inv_stmt = select(WorkspaceInvitation).where(
            WorkspaceInvitation.token_hash == hash_invite_token(body.inviteToken),
            WorkspaceInvitation.status == "pending",
        )
        invitation = (await db.execute(inv_stmt)).scalar_one_or_none()
        if (
            invitation is not None
            and invitation.expires_at > now
            and invitation.email.strip().lower() == normalized_email
        ):
            db.add(
                WorkspaceMember(
                    workspace_id=invitation.workspace_id,
                    user_id=new_user.id,
                    role=invitation.role,
                )
            )
            invitation.status = "accepted"
            # 首次进入优先打开被邀请的团队空间
            active_workspace_id = invitation.workspace_id

    # 3. 持久化最近活跃空间 ID，一次性提交事务（保证原子性：要么全成功，要么全回滚）
    new_user.last_workspace_id = active_workspace_id
    await db.commit()
    await db.refresh(new_user)

    token = security.create_access_token(subject=str(new_user.id))
    user_info = await build_user_info(db, new_user)
    return LoginResult(token=token, user=user_info)
