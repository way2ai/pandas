"""
ORM 数据库对象模型包

按域拆文件，方便外键互引与 Alembic 扫描
"""

# 从同级目录的 base.py 导入 ORM 基类和通用 Mixin（.base 表示当前包下的 base 模块）
from app.models.account import Permission, Role, User, role_permission, user_role

# 必须在这里显式导入所有模型类：
# SQLAlchemy 只有在类被 Python 解释器执行（import）后，才会把表结构注册到 Base.metadata 里
# 否则调用 Base.metadata.create_all(engine) 时会漏建表
from app.models.base import (
    Base,
    CreatedAtMixin,
    DescriptionMixin,
    IdMixin,
    UpdatedAtMixin,
    generate_uuid7,
)
from app.models.workflow import (
    Workflow,
    WorkflowRun,
    WorkflowTrigger,
    WorkflowVersion,
)
from app.models.workspace import (
    Workspace,
    WorkspaceInvitation,
    WorkspaceMember,
)

# __all__ 是 Python 模块的特殊变量（字符串列表）：
# 1. 明确声明这个包对外公开哪些符号，充当“接口清单”
# 2. 告诉 ruff/IDE：上面导入这些类不是“未使用的导入”，不要报警告或删掉它们
__all__ = [
    "Base",
    "CreatedAtMixin",
    "DescriptionMixin",
    "IdMixin",
    "Permission",
    "Role",
    "UpdatedAtMixin",
    "User",
    "Workflow",
    "WorkflowRun",
    "WorkflowTrigger",
    "WorkflowVersion",
    "Workspace",
    "WorkspaceInvitation",
    "WorkspaceMember",
    "generate_uuid7",
    "role_permission",
    "user_role",
]
