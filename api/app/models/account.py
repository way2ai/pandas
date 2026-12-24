"""
用户、角色、权限模型封装

RBAC（Role-Based Access Control）模型，用于基于角色的权限管理

用户模型：User
角色模型：Role
权限模型：Permission
关系表：user_roles, role_permissions
"""

import uuid

from sqlalchemy import Column, ForeignKey, Table, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, CreatedAtMixin, DescriptionMixin, IdMixin


class User(IdMixin, CreatedAtMixin, Base):
    """
    用户模型
    """

    # 表名
    __tablename__ = "users"

    # 字段定义
    # Mapped 表示字段类型映射，mapped_column 用于定义列属性
    # unique=True 表示该字段值唯一
    # default=xxx 表示字段的默认值
    email: Mapped[str] = mapped_column(unique=True)
    name: Mapped[str] = mapped_column()
    password_hash: Mapped[str] = mapped_column()
    is_active: Mapped[bool] = mapped_column(default=True)
    # 记住用户最近一次活跃的 Workspace ID（逻辑外键，跨设备持久化，允许初始为 None）
    last_workspace_id: Mapped[uuid.UUID | None] = mapped_column(default=None)


class Role(IdMixin, DescriptionMixin, Base):
    """
    角色模型
    """

    __tablename__ = "roles"

    name: Mapped[str] = mapped_column(unique=True)


class Permission(IdMixin, DescriptionMixin, Base):
    """
    权限模型
    """

    __tablename__ = "permissions"

    resource: Mapped[str] = mapped_column()
    action: Mapped[str] = mapped_column()

    # resource, action 联合唯一
    __table_args__ = (
        UniqueConstraint("resource", "action", name="uix_resource_action"),
    )


# 用户-角色关系表
user_role = Table(
    "user_roles",
    # metadata 用来指定表的元数据，通常使用 Base.metadata
    # 元数据，用于存储表的结构信息
    Base.metadata,
    # 定义用户-角色关系表的列
    # user_id 外键关联 users 表的 id
    # role_id 外键关联 roles 表的 id
    Column("user_id", ForeignKey("users.id"), primary_key=True),
    Column("role_id", ForeignKey("roles.id"), primary_key=True),
)

# 角色-权限关系表
role_permission = Table(
    "role_permissions",
    Base.metadata,
    Column("role_id", ForeignKey("roles.id"), primary_key=True),
    Column("permission_id", ForeignKey("permissions.id"), primary_key=True),
)
