"""
依赖函数封装

提供 FastAPI 依赖注入所需的函数：
    - get_current_user: 校验 JWT，返回当前登录用户（认证“你是谁”）
    - get_current_workspace: 校验 X-Way2ai-Workspace-Id 成员归属，返回 WorkspaceContext（防线 1）
    - require_workspace_admin: 校验空间内管理员角色 owner/admin（防线 2）
"""

import uuid
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Header
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import security
from app.core.response import BusinessError
from app.extensions import cache
from app.extensions.database import get_db
from app.models import User, WorkspaceMember

# 允许执行空间管理操作（如邀请成员）的角色集合
ADMIN_ROLES = frozenset({"owner", "admin"})


# @dataclass 自动生成 __init__ 等样板代码；frozen=True 表示只读不可变，防止业务代码误改上下文
@dataclass(frozen=True)
class WorkspaceContext:
    """当前请求已通过鉴权的工作空间上下文"""

    workspace_id: uuid.UUID
    user: User
    role: str


async def get_current_user(
    db: Annotated[AsyncSession, Depends(get_db)],
    authorization: Annotated[str | None, Header(alias="X-Way2ai-Authorization")] = None,
) -> User:
    """
    获取当前用户。
    如果请求头缺失或无效，则抛出 BusinessError(401)。

    参数:
        db: 数据库会话
        authorization: 请求头中的授权信息（格式为 "Bearer xxx"）
            - alias: 指定请求头的别名，不写会使用参数名作为请求头名

    返回:
        当前用户 ORM 对象
    """
    if authorization is None:
        raise BusinessError("X-Way2ai-Authorization header missing", code=401)

    if not authorization.startswith("Bearer "):
        raise BusinessError("Invalid token format: Bearer xxx", code=401)
    token = authorization.split(" ")[1]
    if not token:
        raise BusinessError("Invalid token format", code=401)

    try:
        payload = security.decode_access_token(token)
        sub = payload["sub"]
        user_id = uuid.UUID(sub)
    except (ValueError, KeyError) as exc:
        raise BusinessError("Invalid token", code=401) from exc

    user = await db.get(User, user_id)
    if user is None or not user.is_active:
        raise BusinessError("User not found or inactive", code=401)
    return user


async def get_current_workspace(
    # 依赖链：FastAPI 自动先执行 get_current_user 拿到可信的当前用户
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    # 从请求头读取 X-Way2ai-Workspace-Id（HTTP 头大小写不敏感，前端传 X-Way2ai-Workspace-Id 即可匹配）
    raw_workspace_id: Annotated[str | None, Header(alias="X-Way2ai-Workspace-Id")] = None,
) -> WorkspaceContext:
    """
    防线 1（入口统一成员校验）：校验当前登录用户是否属于请求头指定的 Workspace，
    彻底拦截“篡改 X-Way2ai-Workspace-Id 越权访问其他团队”的请求。

    参数:
        current_user: JWT 解析出的当前可信用户
        db: 异步数据库会话
        raw_workspace_id: 请求头 X-Way2ai-Workspace-Id 传入的目标空间 ID 字符串

    返回:
        包含 workspace_id、user、role 的只读 WorkspaceContext 对象
    """
    if not raw_workspace_id:
        raise BusinessError("X-Way2ai-Workspace-Id header missing", code=400)

    try:
        workspace_id = uuid.UUID(raw_workspace_id)
    except ValueError as exc:
        raise BusinessError("Invalid X-Way2ai-Workspace-Id format", code=400) from exc

    ws_id_str = str(workspace_id)
    user_id_str = str(current_user.id)

    # 1. 优先读 Redis 缓存（命中则 0 次 DB 查询）
    role = await cache.get_workspace_member_role(ws_id_str, user_id_str)
    if role is None:
        # 2. 缓存未命中：用唯一索引 (workspace_id, user_id) 查库校验成员关系
        stmt = select(WorkspaceMember.role).where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == current_user.id,
        )
        role = (await db.execute(stmt)).scalar_one_or_none()
        if role is None:
            # 查不到说明不是该空间成员（传了别人的 workspace_id），直接 403 拦截
            raise BusinessError("无权访问该工作空间", code=403)
        # 3. 写入 Redis 缓存供后续请求复用
        await cache.set_workspace_member_role(ws_id_str, user_id_str, role)

    return WorkspaceContext(workspace_id=workspace_id, user=current_user, role=role)


async def require_workspace_admin(
    ctx: Annotated[WorkspaceContext, Depends(get_current_workspace)],
) -> WorkspaceContext:
    """
    防线 2（空间内角色校验）：要求当前用户在目标空间中具备管理员权限（owner 或 admin），
    拦截普通成员执行发邀请、管理空间等高危操作。

    参数:
        ctx: 经 get_current_workspace 校验通过的空间上下文

    返回:
        校验通过的 WorkspaceContext 对象
    """
    if ctx.role not in ADMIN_ROLES:
        raise BusinessError("需要工作空间管理员权限", code=403)
    return ctx
