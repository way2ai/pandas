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
)

# 创建模块级路由器，所有接口自动带上 /auth 前缀，
# 在 Swagger 文档中归类到 auth 标签下
router = APIRouter(prefix="/auth", tags=["auth"])


@router.get("/publicKey")
def get_public_key():
    """
    获取 RSA 公钥接口，供前端在登录或注册前加密用户密码。

    返回:
        统一成功响应字典，data 为包含 PEM 公钥的 PublicKeyResult
    """
    return ok(PublicKeyResult(publicKey=security.get_public_key_pem()))


@router.post("/getCode")
async def get_code(body: GetCodeRequest):
    """
    生成并发送邮箱验证码接口（开发环境打印到控制台并存入 Redis）。

    参数:
        body: 包含目标邮箱的请求体 GetCodeRequest

    返回:
        统一成功响应字典，提示验证码已发送
    """
    code = await cache.generate_and_store_code(body.email)
    print(f"[dev] verify code for {body.email}: {code}")  # TODO: 换成真实发邮件
    return ok(message="验证码已发送")


@router.post("/signin")
async def signin(
    body: LoginRequest,
    # Depends(get_db) 告诉 FastAPI：
    # 请求进来前先执行 get_db() 拿到 db 会话，请求结束后自动关闭
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """
    用户登录接口：校验验证码与密码并签发 JWT 访问令牌。

    参数:
        body: 包含邮箱、加密密码和验证码的请求体 LoginRequest
        db: 依赖注入的异步数据库会话

    返回:
        统一成功响应字典，data 为包含 token 和用户信息的字典
    """
    # Router 层只做三件事：接参数 -> 调 Service -> 包装成统一响应
    result = await service.signin_user(db, body)
    return ok(result.model_dump())


@router.post("/signup")
async def signup(body: LoginRequest, db: Annotated[AsyncSession, Depends(get_db)]):
    """
    用户注册接口：创建新用户账号并签发 JWT 访问令牌。

    参数:
        body: 包含注册邮箱、密码等信息的请求体 LoginRequest
        db: 依赖注入的异步数据库会话

    返回:
        统一成功响应字典，data 为包含 token 和新用户信息的字典
    """
    result = await service.signup_user(db, body)
    return ok(result.model_dump())


@router.get("/me")
async def me(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """
    获取当前登录用户信息接口（含当前活跃空间 ID 与全部所属工作空间列表）。

    参数:
        current_user: 依赖注入解析出的当前登录 User 对象
        db: 依赖注入的异步数据库会话

    返回:
        统一成功响应字典，data 为当前用户及工作空间信息字典
    """
    user = await service.build_user_info(db, current_user)
    return ok(user.model_dump())
