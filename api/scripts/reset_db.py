"""
开发期清空并重建所有数据库表脚本（慎用：仅限本地开发环境！）

用法（在 api/ 目录下执行）:
    uv run python scripts/reset_db.py
"""

import asyncio
import sys
from pathlib import Path

# 将 api/ 根目录加入模块搜索路径，确保直接运行 `python scripts/reset_db.py` 时能导入 app 包
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.extensions.database import engine
from app.models import Base


async def reset_database() -> None:
    """
    先删除 Base.metadata 中注册的所有表，再重新创建全部表结构与索引。

    返回:
        None
    """
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    await engine.dispose()
    print("数据库重建完成，已建表：", sorted(Base.metadata.tables.keys()))


if __name__ == "__main__":
    asyncio.run(reset_database())
