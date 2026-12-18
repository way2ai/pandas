from .base_node import BaseNode, NodeContext
from .condition_node import ConditionNode, ConditionNodeConfig
from .end_node import EndNode, EndNodeConfig
from .http_node import HttpNode, HttpNodeConfig
from .llm_node import LlmNode, LlmNodeConfig
from .start_node import StartNode, StartNodeConfig

__all__ = [
    "NODE_REGISTRY",
    "BaseNode",
    "ConditionNodeConfig",
    "EndNodeConfig",
    "HttpNodeConfig",
    "LlmNodeConfig",
    "NodeContext",
    "StartNodeConfig",
]

# 节点类型 -> 节点执行类的注册表
NODE_REGISTRY: dict[str, type[BaseNode]] = {
    "start": StartNode,
    "llm": LlmNode,
    "condition": ConditionNode,
    "http": HttpNode,
    "end": EndNode,
}
