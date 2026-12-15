"""
认证业务模块的路由定义

包括登录、注册、获取用户信息等接口
"""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import security
from app.core.deps import get_current_user
from app.core.response import ok
from app.extensions import cache
from app.extensions.database import get_db
from app.models.account import User
from app.modules.auth import service
from app.modules.auth.schemas import (
    GetCodeRequest,
    LoginRequest,
    PublicKeyResult,
    UserInfo,
)

# 创建模块级路由器，所有接口自动带上 /auth 前缀，
# 在 Swagger 文档中归类到 auth 标签下
router = APIRouter(prefix="/auth", tags=["auth"])


@router.get("/publicKey")
def get_public_key():
    return ok(PublicKeyResult(publicKey=security.get_public_key_pem()))


@router.post("/getCode")
def get_code(body: GetCodeRequest):
    code = cache.generate_and_store_code(body.email)
    print(f"[dev] verify code for {body.email}: {code}")  # TODO: 换成真实发邮件
    return ok(message="验证码已发送")


@router.post("/signin")
async def signin(
    body: LoginRequest,
    # Depends(get_db) 告诉 FastAPI：
    # 请求进来前先执行 get_db() 拿到 db 会话，请求结束后自动关闭
    db: Annotated[AsyncSession, Depends(get_db)],
):
    # Router 层只做三件事：接参数 -> 调 Service -> 包装成统一响应
    result = await service.signin_user(db, body)
    return ok(result.model_dump())


@router.post("/signup")
async def signup(body: LoginRequest, db: Annotated[AsyncSession, Depends(get_db)]):
    result = await service.signup_user(db, body)
    return ok(result.model_dump())


@router.get("/me")
async def me(current_user: Annotated[User, Depends(get_current_user)]):

    user = UserInfo(
        id=str(current_user.id), email=current_user.email, name=current_user.name
    )
    return ok(user.model_dump())
