"""
LangGraph PostgreSQL Checkpointer（断点持久化）生命周期管理
"""

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.configs import settings

# 全局单例：独立于业务 SQLAlchemy 的 psycopg 异步连接池与 LangGraph 持久化器
_pool: AsyncConnectionPool | None = None
_checkpointer: AsyncPostgresSaver | None = None


def _psycopg_dsn() -> str:
    """将 SQLAlchemy 的 postgresql+asyncpg:// 前缀转为 psycopg 认识的标准 postgresql://"""
    return settings.DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://", 1)


async def init_checkpointer() -> None:
    """
    在 FastAPI lifespan 启动阶段初始化连接池与 Checkpointer，并自动建表（幂等）。
    """
    global _pool, _checkpointer
    _pool = AsyncConnectionPool(
        conninfo=_psycopg_dsn(),
        min_size=2,
        max_size=10,
        open=False,  # 显式设为 False，下面通过 await _pool.open() 异步打开连接池
        kwargs={
            "autocommit": True,  # 必填！setup() 内部 CREATE INDEX CONCURRENTLY 需要自动提交
            "prepare_threshold": 0,  # 禁用服务端预处理语句，兼容 PgBouncer 等连接池代理
            "row_factory": dict_row,  # AsyncPostgresSaver 要求查询行返回 dict 而不是 tuple
        },
    )
    await _pool.open()
    _checkpointer = AsyncPostgresSaver(_pool)
    # 首次启动自动在 PG 初始化 checkpoints / checkpoint_writes / checkpoint_blobs 等内部表
    await _checkpointer.setup()


def get_checkpointer() -> AsyncPostgresSaver | None:
    """获取已初始化的全局 Checkpointer 实例（单测未跑 lifespan 时返回 None）"""
    return _checkpointer


async def close_checkpointer() -> None:
    """在 FastAPI lifespan 关闭阶段优雅关闭 psycopg 连接池"""
    global _pool, _checkpointer
    if _pool is not None:
        await _pool.close()
        _pool = None
        _checkpointer = None
