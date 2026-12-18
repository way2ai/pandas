from collections.abc import (
    AsyncGenerator,  # 异步生成器的类型注解（对应 async def + yield）
)

from sqlalchemy.ext.asyncio import (
    AsyncSession,  # 异步数据库会话类型
    async_sessionmaker,  # 异步会话工厂
    create_async_engine,  # 创建异步数据库引擎
)

from app.configs import settings
from app.models import Base

# 创建异步引擎，按设计文档配好连接池（短事务原则：20 核心 + 10 溢出 = 最多 30 连接）
engine = create_async_engine(
    settings.DATABASE_URL,  # 连接串前缀必须是 postgresql+asyncpg://
    pool_size=20,  # 常驻连接池大小
    max_overflow=10,  # 高峰期最多临时多开 10 个连接
    pool_pre_ping=True,  # 每次借连接前先发轻探针检查连接是否存活，防止 PG 重启后拿死连接报错
    pool_recycle=3600,  # 连接最长存活 1 小时自动回收重建
)

# 创建异步会话工厂（后续工作流引擎里也会直接调用 AsyncSessionLocal() 开独立短事务！）
AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    # 关键避坑！默认 True 会在 commit() 后清空对象属性缓存；
    # 在异步模式下再读取 user.id 会触发隐式同步查询直接报 MissingGreenlet 错误，所以异步必须设 False！
    expire_on_commit=False,
)


# 异步生成器依赖：给 FastAPI 的 Depends(get_db) 使用
async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """
    FastAPI 依赖注入用的异步数据库会话生成器，每个请求自动获取并在结束后归还连接。

    返回:
        AsyncGenerator[AsyncSession, None]: 每次 yield 一个异步数据库会话对象
    """
    # async with 是异步上下文管理器：退出代码块时无论正常还是抛异常，都会自动 await session.close() 归还连接
    async with AsyncSessionLocal() as session:
        yield session


async def load_or_create_database() -> None:
    """
    初始化数据库结构：按 SQLAlchemy ORM 模型定义创建所有尚未存在的数据表。

    返回:
        None
    """
    # engine.begin() 自动开启并提交事务，拿到异步连接 conn
    async with engine.begin() as conn:
        # Base.metadata.create_all 是同步建表方法，异步连接通过 run_sync 安全桥接执行它
        await conn.run_sync(Base.metadata.create_all)
