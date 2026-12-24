from pydantic import BaseModel

from app.modules.workflow.engine.template import render_template

from .base_node import BaseNode


class EndNodeConfig(BaseModel):
    out_text: str = ""


class EndNode(BaseNode):
    def __init__(self, node_id, config):
        super().__init__(node_id, config)
        self.cfg = EndNodeConfig.model_validate(config)

    async def execute(self, state, ctx):
        rendered = render_template(self.cfg.out_text, state["node_outputs"])
        return {"out_text": rendered}
