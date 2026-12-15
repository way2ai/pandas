"""
依赖函数封装

提供 FastAPI 依赖注入所需的函数
    - 获取当前用户
"""

import uuid
from typing import Annotated

from fastapi import Depends, Header
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import security
from app.core.response import BusinessError
from app.extensions.database import get_db
from app.models import User


async def get_current_user(
    db: Annotated[AsyncSession, Depends(get_db)],
    authorization: Annotated[str | None, Header(alias="X-Way2AI-Authorization")] = None,
) -> User:
    """
    获取当前用户。
    如果请求头缺失或无效，则抛出 BusinessError。

    参数:
        db: 数据库会话
        authorization: 请求头中的授权信息（格式为 "Bearer xxx"）
            - alias ：指定请求头的别名，不写会使用参数名作为请求头名

    返回:
        当前用户对象
    """
    if authorization is None:
        # 如果请求头缺失，抛出异常
        raise BusinessError("X-Way2AI-Authorization header missing", code=401)

    if not authorization.startswith("Bearer "):
        # 如果请求头格式不正确，抛出异常
        raise BusinessError("Invalid token format: Bearer xxx", code=401)
    # 提取令牌部分
    token = authorization.split(" ")[1]
    if not token:
        # 如果令牌为空，抛出异常
        raise BusinessError("Invalid token format", code=401)

    try:
        # 解码访问令牌，获取用户 ID
        payload = security.decode_access_token(token)
        # 从 payload 中获取用户 ID（sub 字段）
        sub = payload["sub"]
        # 将用户 ID 转换为 UUID 对象
        user_id = uuid.UUID(sub)
    except (ValueError, KeyError) as exc:
        raise BusinessError("Invalid token", code=401) from exc
    # 从数据库中获取用户对象
    user = await db.get(User, user_id)
    if user is None or not user.is_active:
        # 如果用户不存在或未激活，抛出异常
        raise BusinessError("User not found or inactive", code=401)
    return user
