"""
人工介入审批节点（Phase 2 核心亮点）：
运行到此节点时调用 LangGraph interrupt(payload) 挂起执行并保存断点到 PostgreSQL，
释放并发槽位；待用户在前端提交审批后，通过 /resume 接口传入 Command(resume=...) 恢复执行。
"""

from typing import Any, Literal

from langgraph.types import interrupt
from pydantic import BaseModel, Field

from app.modules.workflow.engine.state import WorkflowState
from app.modules.workflow.engine.template import render_template

from .base_node import BaseNode, NodeContext


class HumanFormField(BaseModel):
    """审批弹窗中的自定义表单字段定义"""

    name: str = Field(..., min_length=1, max_length=50)
    label: str = Field(default="", max_length=100)
    type: Literal["string", "number", "boolean"] = "string"
    required: bool = False


class HumanNodeConfig(BaseModel):
    """人工介入节点配置 Schema"""

    title: str = Field(default="人工审批", min_length=1, max_length=100)
    prompt: str = Field(default="请确认是否继续执行？", max_length=2000)
    form_fields: list[HumanFormField] = Field(default_factory=list)


class HumanNode(BaseNode):
    """人工介入节点：挂起等待审批，恢复后输出 {approved, comment, form_data}"""

    def __init__(self, node_id: str, config: dict[str, Any]) -> None:
        super().__init__(node_id, config)
        self.cfg = HumanNodeConfig.model_validate(config)

    async def execute(self, state: WorkflowState, ctx: NodeContext) -> dict[str, Any]:
        outputs = state["node_outputs"]
        title = str(render_template(self.cfg.title, outputs) or self.cfg.title)
        prompt = str(render_template(self.cfg.prompt, outputs) or self.cfg.prompt)

        # 第一次执行到此处时，interrupt() 会抛出 GraphInterrupt 挂起整张图并持久化快照；
        # 后续 /resume 传入 Command(resume=decision) 后，此处直接返回 decision 字典继续执行！
        decision = interrupt(
            {
                "node_id": self.node_id,
                "title": title,
                "prompt": prompt,
                "form_fields": [f.model_dump() for f in self.cfg.form_fields],
            }
        )

        if not isinstance(decision, dict):
            return {"approved": bool(decision), "comment": "", "form_data": {}}

        return {
            "approved": bool(decision.get("approved", False)),
            "comment": str(decision.get("comment") or ""),
            "form_data": decision.get("form_data")
            if isinstance(decision.get("form_data"), dict)
            else {},
        }
