from typing import Any, Literal

from pydantic import BaseModel, Field

from app.modules.workflow.engine.nodes.base_node import BaseNode

# 顶部补充导入：
from app.modules.workflow.engine.template import render_template, render_value


# 2. Condition 节点的单条判断规则（例如：{{start_1.score}} >= 60）
class ConditionRule(BaseModel):
    # 左值：通常是变量引用模板，如 "{{start_1.score}}"
    variable: str = Field(..., min_length=1)
    # 比较操作符，用 Literal 限定合法集合，避免运行时拼写错误
    operator: Literal[
        "eq", "ne", "gt", "gte", "lt", "lte", "contains", "is_empty", "not_empty"
    ]
    # 右值：is_empty / not_empty 不需要右值，所以允许为 None
    value: Any = None


# Condition 节点的单个分支（对应 React Flow 节点上的一个输出桩 sourceHandle）
class ConditionBranch(BaseModel):
    # handle_id 必须和画布连线的 sourceHandle 对应，如 "handle_1"、"handle_2"
    handle_id: str = Field(..., min_length=1, max_length=50)
    # 分支内多条规则的逻辑组合方式：全部满足(and) 或 任一满足(or)
    logical_operator: Literal["and", "or"] = "and"
    # 每个分支至少要有 1 条判断规则（min_length=1 约束列表长度）
    conditions: list[ConditionRule] = Field(..., min_length=1)


class ConditionNodeConfig(BaseModel):
    # 至少配置 1 个条件分支（索引 0 为 IF，索引 1+ 为 ELIF，按顺序短路匹配）
    branches: list[ConditionBranch] = Field(..., min_length=1)
    # 当所有 IF / ELIF 分支都不满足时的兜底出口 handle 名称，固定 "else"
    default_handle: Literal["else"] = Field(
        default="else",
        frozen=True,
    )


class ConditionNode(BaseNode):
    def __init__(self, node_id, config):
        super().__init__(node_id, config)
        self.cfg = ConditionNodeConfig.model_validate(config)

    async def execute(self, state, ctx):
        """
        按 IF -> ELIF_1 -> ELIF_2 -> ... 顺序依次求值：
        每个分支内部支持多条条件规则按 AND（全部满足）或 OR（任一满足）组合；
        命中首个满足条件的分支后立刻短路返回其 handle_id；若全不满足则走 else 兜底分支。
        """
        outputs = state["node_outputs"]
        for branch in self.cfg.branches:
            results = [_eval_rule(r, outputs) for r in branch.conditions]
            matched = all(results) if branch.logical_operator == "and" else any(results)
            if matched:
                return {"matched_branch": branch.handle_id}

        return {"matched_branch": self.cfg.default_handle}


def _eval_rule(rule: ConditionRule, node_outputs: dict[str, Any]) -> bool:
    """
    对单条条件规则求值（例如 {{start_1.score}} >= 60）。

    参数:
        rule: 单条 ConditionRule 规则对象
        node_outputs: 上游所有已执行节点的输出字典

    返回:
        规则是否满足（True / False）
    """
    # 渲染左右两边的值（纯引用时 render_template 会保留原始类型，如 int 85）
    left = render_template(rule.variable, node_outputs)
    right = render_value(rule.value, node_outputs)
    op = rule.operator

    # 1. 判空类操作符（不需要右值）
    if op == "is_empty":
        return left is None or left == "" or left == [] or left == {}
    if op == "not_empty":
        return not (left is None or left == "" or left == [] or left == {})

    # 2. 相等 / 不等
    if op == "eq":
        return left == right
    if op == "ne":
        return left != right

    # 3. 包含关系（支持字符串包含子串、列表包含元素）
    if op == "contains":
        if left is None:
            return False
        if isinstance(left, (list, dict)):
            return right in left
        return str(right) in str(left)

    # 4. 数值大小比较（gt/gte/lt/lte）：统一转 float，转不动直接返回 False 不崩流程
    try:
        l_num, r_num = float(left), float(right)
    except TypeError, ValueError:
        return False

    if op == "gt":
        return l_num > r_num
    if op == "gte":
        return l_num >= r_num
    if op == "lt":
        return l_num < r_num
    if op == "lte":
        return l_num <= r_num

    return False
