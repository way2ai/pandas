# ABC (Abstract Base Class) + abstractmethod：Python 的抽象基类语法（类似 TS 的 abstract class）
# 强制要求所有子类必须实现 execute() 方法，漏写会在实例化时直接报错
import asyncio
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from app.modules.workflow.engine.state import WorkflowState

# LLM 流式分片回调签名：(node_id, chunk_type, delta) -> None
LlmChunkCallback = Callable[[str, str, str], Awaitable[None]]


@dataclass
class NodeContext:
    """
    节点运行时的上下文容器
    （存放跨节点共享的非状态能力，如 run_id 和 SSE 回调）
    """

    run_id: str
    on_llm_chunk: LlmChunkCallback | None = None
    # 协程级信号量：单次运行最多同时执行 5 个并行节点，其余节点自动排队
    node_semaphore: asyncio.Semaphore = field(
        default_factory=lambda: asyncio.Semaphore(5)
    )


class BaseNode(ABC):
    """所有工作流执行节点的抽象基类"""

    def __init__(self, node_id: str, config: dict[str, Any]) -> None:
        """
        初始化节点实例。

        参数:
            node_id: 画布中的节点唯一 ID（如 "llm_1"）
            config: 该节点的原始配置字典（由各子类用对应的 Pydantic Config 校验解析）
        """
        self.node_id = node_id
        self.raw_config = config

    @abstractmethod
    async def execute(self, state: WorkflowState, ctx: NodeContext) -> dict[str, Any]:
        """
        执行当前节点的核心逻辑（子类必须实现）。

        参数:
            state: LangGraph 当前全局状态（含 inputs、历史 node_outputs 等）
            ctx: 节点运行上下文（含 run_id、流式回调等）

        返回:
            当前节点的输出字典（将由引擎自动写入 state["node_outputs"][self.node_id]）
        """
        ...
