import operator
from typing import Annotated, Any, TypedDict


# Reducer 函数：告诉 LangGraph 当两个并行节点同时返回 node_outputs 时，如何合并而不互相覆盖
def merge_dict(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    # {**old, **new} 是 Python 字典解包合并语法，返回一个新字典（不直接修改原字典）
    return {**old, **new}


# TypedDict：Python 类型提示语法，约束字典里有哪些固定 key 及其类型
class WorkflowState(TypedDict):
    # 工作流初始入参，运行期间只读
    inputs: dict[str, Any]
    # Annotated[类型, 元数据]：LangGraph 利用第二个参数作为状态合并规则（Reducer）
    # 每个节点跑完只需返回 {"node_outputs": {self.id: result}}，LangGraph 自动合并进大字典
    node_outputs: Annotated[dict[str, Any], merge_dict]
    # operator.add 是加法函数：每个节点返回 {"step_count": 1}，LangGraph 自动累加，用于拦截 >50 步
    step_count: Annotated[int, operator.add]
    # End 节点最终汇总的输出
    final_output: Annotated[dict[str, Any], merge_dict]
