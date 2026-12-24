"""
工作空间模块的 Pydantic 请求/响应校验模型
"""

import datetime
import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.modules.auth.schemas import WorkspaceSummary


class WorkspaceCreateRequest(BaseModel):
    """创建新工作空间请求"""

    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)


class WorkspaceSwitchRequest(BaseModel):
    """切换当前工作空间请求"""

    workspaceId: uuid.UUID


class WorkspaceListResult(BaseModel):
    """当前用户的工作空间列表响应"""

    currentWorkspaceId: str | None
    items: list[WorkspaceSummary]


class WorkspaceMemberItem(BaseModel):
    """空间成员列表项"""

    userId: str
    email: str
    name: str
    role: str
    joinedAt: datetime.datetime


class InvitationCreateRequest(BaseModel):
    """管理员发起空间邀请请求"""

    # EmailStr 由 Pydantic + email-validator 自动校验邮箱格式
    email: EmailStr
    # Literal 约束角色只能是 admin 或 member，禁止通过邀请直接赋予 owner
    role: Literal["admin", "member"] = "member"


class InvitationCreateResult(BaseModel):
    """创建邀请响应（开发环境直接返回 inviteToken 便于复制邀请链接）"""

    id: str
    workspaceId: str
    email: str
    role: str
    inviteToken: str
    expiresAt: datetime.datetime
    isRegistered: bool


class PendingInvitationItem(BaseModel):
    """发给当前登录用户的待处理邀请列表项"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    workspaceId: str
    workspaceName: str
    role: str
    inviterEmail: str
    expiresAt: datetime.datetime


class AcceptByTokenRequest(BaseModel):
    """通过邀请令牌接受邀请请求"""

    inviteToken: str = Field(min_length=1)


class InvitationPreviewResult(BaseModel):
    """未登录也可查看的邀请链接预览信息（前端据此判断引导登录还是注册）"""

    workspaceName: str
    email: str
    role: str
    isRegistered: bool
    expiresAt: datetime.datetime
