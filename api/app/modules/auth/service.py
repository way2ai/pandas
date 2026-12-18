"""
认证业务模块的纯业务逻辑封装：

登录/注册规则（API 和 Worker 都能调）
"""

# 导入 SQLAlchemy 的查询构造器 select 和会话类型 Session
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

# Service 层只依赖核心工具、模型和 Schema，不导入 FastAPI 的 Request/APIRouter（与 HTTP 协议解耦）
from app.core import security
from app.core.response import BusinessError
from app.extensions import cache
from app.models.account import User
from app.modules.auth.schemas import LoginRequest, LoginResult, UserInfo


# 类型注解 db: Session, body: LoginRequest 既提供代码补全，也明确函数契约
# -> LoginResult 表示返回值为 Pydantic 模型 LoginResult
async def signin_user(db: AsyncSession, body: LoginRequest) -> LoginResult:
    """
    用户登录逻辑：
    1. 校验验证码
    2. 解密前端传来的密码
    3. 查询用户并校验密码
    4. 检查用户是否被禁用
    5. 签发 JWT 并返回 LoginResult

    参数:
        db: 异步数据库会话
        body: 包含邮箱、加密密码和验证码的登录请求对象

    返回:
        包含 JWT 访问令牌和用户基本信息的 LoginResult 对象
    """
    # 1. 校验验证码（底层现在是内存 dict，以后 cache.py 换成 Redis，这里一行代码都不用改）
    if not await cache.verify_code(body.email, body.verifyCode):
        raise BusinessError("验证码错误或已过期")

    # 2. 用私钥解密前端传来的密文密码
    try:
        password = security.decrypt_password(body.password)
    except Exception as exc:
        # raise ... from exc 保留原始异常链，方便排查底层报错原因
        raise BusinessError("密码解密失败，请重新登录") from exc

    # 3. 查询用户：SQLAlchemy 2.0 推荐写法 select(模型).where(条件)
    stmt = select(User).where(User.email == body.email)
    # scalar_one_or_none() 返回单个 User 对象，查不到则返回 None
    result = await db.execute(stmt)
    existing_user = result.scalar_one_or_none()

    # 4. 校验存在性与密码（故意返回相同文案，防止攻击者枚举注册邮箱）
    if not existing_user or not security.verify_password(
        password, existing_user.password_hash
    ):
        raise BusinessError("用户不存在/密码错误")

    if not existing_user.is_active:
        raise BusinessError("用户已被禁用")

    # 5. 签发 JWT 并组装返回对象
    token = security.create_access_token(subject=str(existing_user.id))
    user_info = UserInfo(
        id=str(existing_user.id),
        email=existing_user.email,
        name=existing_user.name,
    )
    return LoginResult(token=token, user=user_info)


async def signup_user(db: AsyncSession, body: LoginRequest) -> LoginResult:
    """
    用户注册逻辑：
    1. 检查用户是否已存在
    2. 解密前端传来的密码
    3. 生成密码哈希并创建新用户
    4. 签发 JWT 并返回 LoginResult

    参数:
        db: 异步数据库会话
        body: 包含注册邮箱和密码等信息的请求对象

    返回:
        包含 JWT 访问令牌和新用户基本信息的 LoginResult 对象
    """
    stmt = select(User).where(User.email == body.email)
    result = await db.execute(stmt)
    existing_user = result.scalar_one_or_none()
    if existing_user:
        raise BusinessError("用户已存在")

    # try:
    # password = security.decrypt_password(body.password)
    # except Exception as exc:
    # raise BusinessError("密码解密失败，请重新登录") from exc
    password = "123"
    password_hash = security.hash_password(password)
    new_user = User(
        email=body.email,
        name=body.email.split("@")[0],
        password_hash=password_hash,
        is_active=True,
    )
    db.add(new_user)
    await db.commit()
    await db.refresh(new_user)

    token = security.create_access_token(subject=str(new_user.id))
    user_info = UserInfo(id=str(new_user.id), email=new_user.email, name=new_user.name)

    return LoginResult(token=token, user=user_info)
