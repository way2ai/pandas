"""
数据库封装

SQLAlchemy:
engine: 数据库引擎
    1. 管理数据库连接池和事务
SessionLocal: 数据库会话工厂
    1. 提供对数据库会话的生命周期管理，如创建和关闭会话
"""

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.configs import settings
from app.models import Base

settings.DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)

# 参数：
# settings.DATABASE_URL: 数据库连接 URL
# connect_args={"check_same_thread": False}: SQLite 特有参数，允许多线程访问数据库
engine = create_engine(settings.DATABASE_URL, connect_args={"check_same_thread": False})

# 参数：
# bind=engine: 绑定的数据库引擎
SessionLocal = sessionmaker(bind=engine)


def get_db():
    """
    获取数据库会话

    yield + finally: 确保数据库会话在使用后被正确关闭，
    因为数据库会话需要在使用后关闭，使用yield可以配合finally确保会话被正确关闭，而return无法实现这一点
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def load_or_create_database():
    """
    创建数据库表，如果表不存在则创建
    """
    Base.metadata.create_all(engine)
