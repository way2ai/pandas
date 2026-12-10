"""
连接 数据库，初始化 SQLAlchemy 引擎和会话
"""

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from .models import Base
from .src.api import config

config.DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)

engine = create_engine(config.DATABASE_URL, connect_args={"check_same_thread": False})

SessionLocal = sessionmaker(bind=engine)


def get_db():
    """
    获取数据库会话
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
