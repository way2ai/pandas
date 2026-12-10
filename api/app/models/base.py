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
        DateTime(timezone=True), default=lambda: datetime.datetime.now(datetime.UTC)
    )
