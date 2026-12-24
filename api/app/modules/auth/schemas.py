"""
认证业务模块的 Pydantic 请求/响应校验模型
"""

from pydantic import BaseModel, Field


class GetCodeRequest(BaseModel):
    email: str


class LoginRequest(BaseModel):
    email: str
    password: str
    verifyCode: str
    # 可选：未注册用户通过邀请链接注册时携带的邀请令牌，注册成功后自动加入目标空间
    inviteToken: str | None = None


class WorkspaceSummary(BaseModel):
    """返回给前端的工作空间摘要信息"""

    id: str
    name: str
    role: str
    isDefault: bool


class UserInfo(BaseModel):
    id: str
    email: str
    name: str
    # 最近一次活跃的空间 ID（后端持久化在 users.last_workspace_id）
    currentWorkspaceId: str | None = None
    # 当前用户所属的全部工作空间列表
    workspaces: list[WorkspaceSummary] = Field(default_factory=list)


class LoginResult(BaseModel):
    token: str
    user: UserInfo


class PublicKeyResult(BaseModel):
    publicKey: str
