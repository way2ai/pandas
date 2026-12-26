from typing import Literal

from pydantic import BaseModel, Field

from app.core.model_runtime.llm_client import stream_chat
from app.modules.workflow.engine.state import WorkflowState
from app.modules.workflow.engine.template import render_template

from .base_node import BaseNode, NodeContext


class ModelParams(BaseModel):
    """LLM 模型参数配置"""

    # 温度：
    # 越低越严谨确定（适合代码/分类/抽取，如 0~0.3），
    # 越高越发散有创意（适合写作，如 0.8~1.2）
    temperature: float = Field(default=0.7, ge=0.0, le=2.0)
    # 固定随机种子，尽量让相同输入复现相同输出（用于调试/评测）
    seed: int | None = Field(default=None, ge=0)
    # 最大 token 数限制
    max_tokens: int | None = Field(default=None, ge=1)
    # 停止词列表
    stop: list[str] | None = Field(default=None)
    # 一次生成几条候选回复
    n: int = Field(default=1, ge=1, le=3)
    # 存在惩罚。值越大，越鼓励模型聊没提过的新话题。
    presence_penalty: float = Field(default=0.0, ge=-2.0, le=2.0)
    # 频率惩罚。值越大，越抑制模型反复说同一个词。
    frequency_penalty: float = Field(default=0.0, ge=-2.0, le=2.0)
    # （部分推理模型如 o3 / Gemini / DeepSeek 扩展）：控制思考深度
    reasoning_effort: Literal["low", "medium", "high"] | None = Field(default=None)


class LlmNodeConfig(BaseModel):
    """LLM 节点配置 Schema"""

    model_name: str = Field(..., min_length=1)
    model_provider: str = Field(..., min_length=1)
    model_params: ModelParams = Field(default_factory=ModelParams)
    system_prompt: str = Field(default="", max_length=2000)
    user_prompt: str = Field(..., min_length=1, max_length=2000)
    timeout_sec: int = Field(default=60, ge=1, le=300)
    retry_count: int = Field(default=0, ge=0, le=3)
    separate_reasoning: bool = True


class LlmNode(BaseNode):
    """LLM 节点：调用 LLM 模型生成文本输出"""

    def __init__(self, node_id, config):
        super().__init__(node_id, config)
        self.cfg = LlmNodeConfig.model_validate(config)

    async def execute(self, state: WorkflowState, ctx: NodeContext):
        """

        参数:
            state: 当前工作流状态对象，包含输入、输出、步数等信息
            ctx: 节点运行上下文，包含 run_id 和 on_llm_chunk 回

        返回:
            dict: 包含 reasoning_content、text 和 usage 的字典
        """
        system_prompt = render_template(self.cfg.system_prompt, state["node_outputs"])
        user_prompt = render_template(self.cfg.user_prompt, state["node_outputs"])

        async def _on_chunk(chunk_type: str, delta: str) -> None:
            await ctx.on_llm_chunk(self.node_id, chunk_type, delta)

        res = await stream_chat(
            user_prompt=user_prompt,
            system_prompt=system_prompt,
            model_name=self.cfg.model_name,
            model_provider=self.cfg.model_provider,
            temperature=self.cfg.model_params.temperature,
            timeout_sec=self.cfg.timeout_sec,
            separate_reasoning=self.cfg.separate_reasoning,
            on_chunk=_on_chunk if ctx.on_llm_chunk is not None else None,
        )
        return {
            "reasoning_content": res.reasoning_content,
            "text": res.text,
            "usage": res.usage,
        }
