from typing import Any, Literal

from pydantic import BaseModel, Field

from app.modules.workflow.engine.state import WorkflowState

from .base_node import BaseNode, NodeContext


# 1. Start 节点的单个入参定义（子模型：把复杂结构拆小，可读性和复用性更高）
class StartVariable(BaseModel):
    # 变量名必填，且限制 1~50 字符（... 在 Pydantic Field 中表示必填）
    name: str = Field(..., min_length=1, max_length=50)
    # 用 Literal 充当轻量枚举，传入其他字符串时 Pydantic 自动报校验错误
    type: Literal["string", "number", "boolean", "object", "array"] = "string"
    # 是否必填，默认 False
    required: bool = False
    # 可选默认值：Any 表示任意类型，默认 None
    default: Any = None


class StartNodeConfig(BaseModel):
    # default_factory=list：每次创建对象时自动调用 list() 生成一个全新空列表
    variables: list[StartVariable] = Field(default_factory=list)
    # 是否开启 Web 入口文件上传功能（开启后 Web 对话框才展示回形针附件图标）
    file_upload_enabled: bool = False
    # 单次对话允许上传的最大附件数量
    max_files: int = Field(default=5, ge=1, le=10)
    # 单个附件最大体积（MB）
    max_file_size_mb: int = Field(default=10, ge=1, le=50)


class StartNode(BaseNode):
    """开始节点：校验工作流必填入参、补齐默认值，并透传给下游节点"""

    def __init__(self, node_id: str, config: dict[str, Any]) -> None:
        # 调用父类 BaseNode 的初始化方法，存下 node_id 和 raw_config
        super().__init__(node_id, config)
        # 提前解析成强类型 StartNodeConfig
        # 后续写 self.cfg.variables 时 IDE 有完整自动补全
        self.cfg = StartNodeConfig.model_validate(config)

    async def execute(self, state: WorkflowState, ctx: NodeContext) -> dict[str, Any]:
        """
        参数:
            state: 全局状态，从 state["inputs"] 读取外部传入的初始参数
            ctx: 运行上下文
        返回:
            整理后的入参字典（下游通过 {{start_1.变量名}} 引用）
        """
        # dict(...) 浅拷贝一份，避免直接修改 state["inputs"] 原始字典
        inputs = dict(state.get("inputs", {}))

        # 遍历 Start 节点配置的变量声明：校验必填项、补齐默认值
        for var in self.cfg.variables:
            if var.name not in inputs or inputs[var.name] is None:
                if var.default is not None:
                    inputs[var.name] = var.default
                elif var.required:
                    # 抛出 ValueError，引擎外层会捕获并转为 node_failed 事件
                    raise ValueError(f"缺少必填入参: {var.name}")

        # 默认透传对话输入框 query 与上传附件列表 files，方便下游通过 start 节点引用
        inputs.setdefault("query", "")
        if not isinstance(inputs.get("files"), list):
            inputs["files"] = []

        return inputs
