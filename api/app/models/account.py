"""
用户、角色、权限模型封装

RBAC（Role-Based Access Control）模型，用于基于角色的权限管理

用户模型：User
角色模型：Role
权限模型：Permission
关系表：user_roles, role_permissions
"""

from sqlalchemy import Column, ForeignKey, Table, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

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

    # 关系定义
    # Mapped 表示关系类型映射，relationship 用于定义关联关系
    # secondary 表示中间表，back_populates 表示双向关联字段名称
    roles: Mapped[list["Role"]] = relationship(
        secondary="user_roles", back_populates="users"
    )


class Role(IdMixin, DescriptionMixin, Base):
    """
    角色模型
    """

    __tablename__ = "roles"

    name: Mapped[str] = mapped_column(unique=True)

    users: Mapped[list["User"]] = relationship(
        secondary="user_roles", back_populates="roles"
    )
    permissions: Mapped[list["Permission"]] = relationship(
        secondary="role_permissions", back_populates="roles"
    )


class Permission(IdMixin, DescriptionMixin, Base):
    """
    权限模型
    """

    __tablename__ = "permissions"

    resource: Mapped[str] = mapped_column()
    action: Mapped[str] = mapped_column()

    roles: Mapped[list["Role"]] = relationship(
        secondary="role_permissions", back_populates="permissions"
    )

    # resource, action 联合唯一
    __table_args__ = (
        UniqueConstraint("resource", "action", name="uix_resource_action"),
    )


user_role = Table(
    """
    用户-角色关系表
    """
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
role_permission = Table(
    """
    角色-权限关系表
    """
    "role_permissions",
    Base.metadata,
    Column("role_id", ForeignKey("roles.id"), primary_key=True),
    Column("permission_id", ForeignKey("permissions.id"), primary_key=True),
)
