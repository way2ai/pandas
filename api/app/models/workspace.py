"""
工作空间（多租户）ORM 模型
包含：Workspace, WorkspaceMember, WorkspaceInvitation

设计规范：
1. 采用逻辑外键（不建物理 ForeignKey），便于未来高并发扩展及按 workspace_id 水平分片
2. 遵循 B-Tree 最左前缀原则：已有以 workspace_id 打头的联合唯一约束/索引时，不再重复建单列索引
"""

import datetime
import uuid

from sqlalchemy import Boolean, DateTime, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, CreatedAtMixin, DescriptionMixin, IdMixin, UpdatedAtMixin


class Workspace(IdMixin, DescriptionMixin, CreatedAtMixin, UpdatedAtMixin, Base):
    """工作空间主表（租户实体，替代原 Phase 1 临时的 team_id）"""

    __tablename__ = "workspaces"

    # 空间名称，最长 100 字符
    name: Mapped[str] = mapped_column(String(100))

    # 逻辑外键：空间创建者/所有者（对应 users.id）
    owner_id: Mapped[uuid.UUID] = mapped_column(index=True)

    # 是否为用户的个人默认空间（注册时自动创建，兜底防止用户退出所有团队后无空间可用）
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)


class WorkspaceMember(IdMixin, CreatedAtMixin, UpdatedAtMixin, Base):
    """工作空间成员关系表（多对多关联 users 与 workspaces，并承载空间级角色）"""

    __tablename__ = "workspace_members"

    # 逻辑外键：空间 ID（最左前缀已被联合唯一约束 uix_workspace_member 覆盖，不再加单列 index=True）
    workspace_id: Mapped[uuid.UUID] = mapped_column()

    # 逻辑外键：用户 ID（不在联合索引最左，单独建索引用于查询“当前用户加入了哪些空间”）
    user_id: Mapped[uuid.UUID] = mapped_column(index=True)

    # 空间内角色：owner（所有者）/ admin（管理员，可发邀请）/ member（普通成员）
    role: Mapped[str] = mapped_column(String(20), default="member")

    __table_args__ = (
        # 联合唯一约束（PG 自动建唯一索引）：
        # 1. 防止同一用户重复加入同一空间
        # 2. 覆盖入口鉴权 WHERE workspace_id = ? AND user_id = ? 以及“查某空间成员列表”
        UniqueConstraint("workspace_id", "user_id", name="uix_workspace_member"),
    )


class WorkspaceInvitation(IdMixin, CreatedAtMixin, UpdatedAtMixin, Base):
    """工作空间邀请表（支持邀请已注册用户和未注册邮箱）"""

    __tablename__ = "workspace_invitations"

    # 逻辑外键：目标空间 ID（用于管理员查看本空间发出的邀请列表）
    workspace_id: Mapped[uuid.UUID] = mapped_column(index=True)

    # 被邀请人邮箱（建索引：新用户注册或老用户登录时可查询待处理邀请）
    email: Mapped[str] = mapped_column(String(255), index=True)

    # 邀请赋予的空间角色：admin / member
    role: Mapped[str] = mapped_column(String(20), default="member")

    # 逻辑外键：发起邀请的管理员用户 ID
    inviter_id: Mapped[uuid.UUID] = mapped_column()

    # 邀请令牌的 SHA-256 哈希值（不存明文 token，防止数据库泄露导致邀请链接被冒用）
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)

    # 邀请状态：pending（待接受）/ accepted（已接受）/ expired（已过期）/ revoked（已撤销）
    status: Mapped[str] = mapped_column(String(20), default="pending")

    # 邀请过期时间（UTC）
    expires_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True))
