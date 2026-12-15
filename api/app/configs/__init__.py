"""
配置包

TODO：按 db/redis/llm 等模块拆分
"""

# 从同级 settings.py 导入 settings 实例对象
# 这样项目里原有的 `from app.configs import settings` 全部无需改动！
from .settings import settings

# __all__ 明确声明对外公开的符号（Python 模块规范）
__all__ = ["settings"]
