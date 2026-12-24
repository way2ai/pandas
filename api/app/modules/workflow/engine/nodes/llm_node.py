from pydantic import BaseModel, Field

from app.core.model_runtime.llm_client import stream_chat
from app.modules.workflow.engine.state import WorkflowState
from app.modules.workflow.engine.template import render_template

from .base_node import BaseNode, NodeContext


class ModelParams(BaseModel):
    """LLM 模型参数配置"""

    temperature: float = Field(default=0.7, ge=0.0, le=2.0)
    top_p: float | None = Field(default=None, ge=0.0, le=1.0)
    top_k: int | None = Field(default=None, ge=1)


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
        system_prompt = render_template(self.cfg.system_prompt, state["node_outpus"])
        user_prompt = render_template(self.cfg.user_prompt, state["node_outputs"])

        async def _on_chunk(chunk_type: str, delta: str) -> None:
            await ctx.on_llm_chunk(self.node_id, chunk_type, delta)

        res = await stream_chat(
            user_prompt=user_prompt,
            system_prompt=system_prompt,
            model_name=self.cfg.model_name,
            model_provider=self.cfg.model_provider,
            temperature=self.cfg.model_params.temperature,
            top_p=self.cfg.model_params.top_p,
            timeout_sec=self.cfg.timeout_sec,
            separate_reasoning=self.cfg.separate_reasoning,
            on_chunk=_on_chunk if ctx.on_llm_chunk is not None else None,
        )
        return {
            "reasoning_content": res.reasoning_content,
            "text": res.text,
            "usage": res.usage,
        }
