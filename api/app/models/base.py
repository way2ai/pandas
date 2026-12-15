"""
基础对象模型封装

DeclarativeBase：SQLAlchemy 声明性基类
Base：所有模型的基类
IdMixin：提供 id 字段
DescriptionMixin：提供 description 字段
CreatedAtMixin：提供 created_at 字段
"""

import datetime
import uuid

from sqlalchemy import DateTime
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class IdMixin:
    """
    提供 id 字段的 Mixin
    """

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
    )


class DescriptionMixin:
    """
    提供 description 字段的 Mixin
    """

    description: Mapped[str | None] = mapped_column()


class CreatedAtMixin:
    """
    提供 created_at 字段的 Mixin
    """

    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True),  # 时区信息，确保存储为 UTC 时间
        default=lambda: datetime.datetime.now(datetime.UTC),
    )


class UpdatedAtMixin:
    """
    提供 updated_at 字段的 Mixin
    """

    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True),
        # default：插入新记录时的默认值（用 lambda 保证每次插入取当前最新时间，而不是程序启动时间）
        default=lambda: datetime.datetime.now(datetime.UTC),
        # onupdate：通过 ORM 更新该记录时，SQLAlchemy 自动刷新为当前 UTC 时间
        onupdate=lambda: datetime.datetime.now(datetime.UTC),
    )
