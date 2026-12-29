# re：Python 正则表达式标准库
import re

# defaultdict：访问不存在的 key 时自动生成默认值（如空列表），写邻接表非常顺手
# deque：双端队列，popleft() 是 O(1)，写 BFS（广度优先搜索）的标准数据结构
from collections import Counter, defaultdict, deque

# Literal 是 Python 类型提示：限定字段的值只能是列出的这几个字面量之一
from typing import Any, Literal

# ValidationError：Pydantic 校验失败时抛出的异常类，e.errors() 能拿到每一条具体字段错误
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .nodes import (
    ConditionNodeConfig,
    EndNodeConfig,
    HttpNodeConfig,
    HumanNodeConfig,
    LlmNodeConfig,
    StartNodeConfig,
)


# 节点在画布上的二维坐标（float 同时兼容整数 100 和小数 100.5）
class NodePosition(BaseModel):
    x: float
    y: float


# 节点内部 data 字段：存放展示名称和各节点专属 config
class NodeData(BaseModel):
    # dict[str, Any]，留给 validator.py 按 node.type 查表精准校验
    config: dict[str, Any] = Field(default_factory=dict)


# 单个节点
class GraphNode(BaseModel):
    # 例如：llm_1
    id: str = Field(..., min_length=1, max_length=64)
    # 例如：提取用户意图llm
    label: str = Field(default="", max_length=100)
    # 节点类型（Phase 1 核心 5 节点 + Phase 2 人工介入 human 节点）
    type: Literal["start", "llm", "condition", "http", "human", "end"]
    # 坐标
    position: NodePosition
    # 不同类型节点私有数据
    data: NodeData


# 连接两个节点的有向边
class GraphEdge(BaseModel):
    # populate_by_name=True：既允许传 JSON 的 alias("sourceHandle")，也允许 Python 传字段名("source_handle")
    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(..., min_length=1, max_length=64)
    label: str | None = Field(default=None, max_length=100)
    # 起点节点 ID
    source: str = Field(..., min_length=1)
    # 终点节点 ID
    target: str = Field(..., min_length=1)
    # condition 节点多出口时，用来区分是从哪个分支连出去的；
    source_handle: str | None = Field(default=None, alias="sourceHandle")


# 会话变量声明（存储于 GraphDSL 顶层，运行期在同一个 conversation_id 对话期间生效）
class ConversationVariable(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    type: Literal["string", "number", "boolean", "object", "array"] = "string"
    default_value: Any = None
    description: str = Field(default="", max_length=200)


# 画布 DSL 顶层模型
class GraphDSL(BaseModel):
    version: str = "1.0"
    # 按 workflow.md 约定：单画布硬限制最多 100 个节点，防大 JSONB 拖垮数据库
    nodes: list[GraphNode] = Field(default_factory=list, max_length=100)
    edges: list[GraphEdge] = Field(default_factory=list)
    # 自定义会话变量列表（会话期间生效，节点内通过 {{conversation.xxx}} 引用）
    conversation_variables: list[ConversationVariable] = Field(
        default_factory=list, max_length=50
    )


# 静态校验单条错误（前端可按 node_id/edge_id 直接在画布上标红定位）
class ValidationErrorItem(BaseModel):
    # 全局图级错误（如缺少 start 节点）时 node_id 为 None；节点级错误则填具体节点 ID
    node_id: str | None = None
    # 连线 ID（edge.id）或 None，表示错误是针对某条连线的
    edge_id: str | None = None
    # 出错的具体字段路径，如 "config.timeout_sec"
    field: str | None = None
    # 面向用户可读的中文错误提示
    message: str


# POST /api/workflows/{id}/validate 接口的返回数据
class WorkflowValidateResult(BaseModel):
    valid: bool
    errors: list[ValidationErrorItem] = Field(default_factory=list)


# 节点类型 -> 配置 Schema 的注册表
# type[BaseModel] 是 Python 3.9+ 类型注解，表示“BaseModel 或其任意子类”
NODE_CONFIG_SCHEMAS: dict[str, type[BaseModel]] = {
    "start": StartNodeConfig,
    "condition": ConditionNodeConfig,
    "llm": LlmNodeConfig,
    "http": HttpNodeConfig,
    "human": HumanNodeConfig,
    "end": EndNodeConfig,
}

# 编译一次正则放模块顶部（性能更好，避免每次循环重复编译）
# 匹配形如 {{start_1.query}} 或 {{ llm_1.usage.total_tokens }}，括号 () 表示捕获分组
TEMPLATE_REF_PATTERN = re.compile(r"\{\{\s*([a-zA-Z0-9_-]+)\.([a-zA-Z0-9_.-]+)\s*\}\}")

# 系统内置命名空间（均为保留关键字，禁止作为普通节点 ID）
# frozenset 是不可变集合：查找时间复杂度 O(1)，且防止运行期被意外修改
SYSTEM_NAMESPACE = "sys"
CONVERSATION_NAMESPACE = "conversation"
USER_INPUT_NAMESPACE = "userinput"
START_INPUT_NAMESPACE = "startinput"
RESERVED_NAMESPACES: frozenset[str] = frozenset(
    {
        SYSTEM_NAMESPACE,
        CONVERSATION_NAMESPACE,
        USER_INPUT_NAMESPACE,
        START_INPUT_NAMESPACE,
    }
)
SYSTEM_GLOBAL_FIELDS: frozenset[str] = frozenset(
    {"workflow_id", "conversation_id", "workflow_run_id"}
)
INPUT_BUILTIN_FIELDS: frozenset[str] = frozenset({"query", "files"})


def validate_graph(raw_graph: dict[str, Any]) -> WorkflowValidateResult:
    """
    校验 DSL：
    1. DSL 解析
    2. 节点 ID 唯一性校验
    3. 逐节点 Config 校验
    4. 其他校验

    参数:
        raw_graph: 工作流原始 DSL

    返回:
        校验结果
    """
    errors: list[ValidationErrorItem] = []

    # DSL 解析
    try:
        dsl = GraphDSL.model_validate(raw_graph)
    except ValidationError as exc:
        for err in exc.errors():
            # node.0.id
            field_path = ".".join(map(str, err["loc"]))
            errors.append(
                ValidationErrorItem(field=field_path, message=f"不合法：{err['msg']}")
            )
        return WorkflowValidateResult(valid=False, errors=errors)

    # node.id 不能重复，也不能占用系统保留命名空间 sys / conversation
    node_map: dict[str, GraphNode] = {}
    for node in dsl.nodes:
        if node.id in RESERVED_NAMESPACES:
            errors.append(
                ValidationErrorItem(
                    node_id=node.id,
                    message=f"节点 ID 不能使用系统保留关键字：{node.id}",
                )
            )
        if node.id in node_map:
            errors.append(
                ValidationErrorItem(node_id=node.id, message=f"节点 ID 重复：{node.id}")
            )
        node_map[node.id] = node

    # 会话变量名不能重复
    conv_var_names: set[str] = set()
    for cv in dsl.conversation_variables:
        if cv.name in conv_var_names:
            errors.append(
                ValidationErrorItem(
                    field="conversation_variables",
                    message=f"会话变量名重复：{cv.name}",
                )
            )
        conv_var_names.add(cv.name)

    # edge.id 不能重复
    edge_counter = Counter(edge.id for edge in dsl.edges)
    for edge_id, count in edge_counter.items():
        if count > 1:
            errors.append(
                ValidationErrorItem(edge_id=edge_id, message=f"边 ID 重复：{edge_id}")
            )

    # 逐节点 Config 校验
    parsed_config: dict[str, BaseModel] = {}
    for node in dsl.nodes:
        # 根据 node.type 获取对应的类（对应上了 node 下的 `data.config` 字段）
        schema_cls = NODE_CONFIG_SCHEMAS[node.type]
        try:
            parsed_config[node.id] = schema_cls.model_validate(node.data.config)
        except ValidationError as exc:
            for err in exc.errors():
                field_path = "config." + ".".join(map(str, err["loc"]))
                errors.append(
                    ValidationErrorItem(
                        node_id=node.id, field=field_path, message=err["msg"]
                    )
                )

    # 其他校验
    ## 校验 start 节点数量
    start_node = _check_start_counts(dsl.nodes, errors)
    ## 校验边端点 + （source-target-source_handle）唯一性 + BFS 校验起点可达性
    adjacency, reverse_adjacency = _check_edges_and_reachability(
        dsl.edges, node_map, start_node, errors
    )
    ## 校验 condition 节点的所有分支
    _check_condition_edges(dsl.nodes, dsl.edges, parsed_config, errors)
    ## 校验节点配置中的模板变量引用（含 sys 全局变量与 conversation 会话变量）
    _check_template_refs(dsl.nodes, reverse_adjacency, conv_var_names, errors)
    ## 校验 HTTP 节点中文件类型字段（binary / form-data file）只能引用文件类型变量
    _check_http_file_refs(dsl.nodes, node_map, parsed_config, errors)
    ## 校验是否存在死循环（有向图判环，三色 DFS）
    _check_cycle(node_map, adjacency, errors)

    # 没有任何错误即 valid=True
    return WorkflowValidateResult(valid=len(errors) == 0, errors=errors)


def _check_cycle(
    node_map: dict[str, GraphNode],
    adjacency: dict[str, list[str]],
    errors: list[ValidationErrorItem],
):
    """
    检测死循环（三色 DFS 判环）。

    参数:
        node_map: 节点 ID -> GraphNode 字典
        adjacency: 邻接表（节点 ID -> 下游节点 ID 列表）
        errors: 错误收集列表
    返回:
        None（发现死循环时向 errors 追加错误）
    """
    # 记录每个节点的访问颜色：0=未访问，1=正在当前递归路径上，2=已彻底检查完毕
    color: dict[str, int] = {}

    def has_cycle(u: str) -> bool:
        """
        内部递归 DFS 辅助函数：从节点 u 出发检测有向图中是否存在环。

        参数:
            u: 当前正在访问的节点 ID

        返回:
            从 u 出发检测到环时返回 True（并向 errors 追加错误），否则返回 False
        """
        # 刚进入节点 u，涂成 1（灰色：正在探索中）
        color[u] = 1

        for v in adjacency[u]:
            v_color = color.get(v, 0)
            if v_color == 1:
                # 下游 v 也在当前路径上（灰色）-> 形成环
                errors.append(
                    ValidationErrorItem(node_id=u, message=f"监测到死循环({u} -> {v})")
                )
                return True
            if v_color == 0 and has_cycle(v):
                # 下游 v 还没访问过，递归进去探路；如果里面发现了环，直接层层返回 True
                return True

        # u 的所有下游都探完了且安全，涂成 2（黑色）
        color[u] = 2
        return False

    # 遍历所有节点，防止孤立子图漏检
    for node_id in node_map:
        if color.get(node_id, 0) == 0 and has_cycle(node_id):
            # 发现死循环后跳出外层循环，避免重复报同类错
            break


def _check_condition_edges(
    nodes: list[GraphNode],
    edges: list[GraphEdge],
    parsed_configs: dict[str, BaseModel],
    errors: list[ValidationErrorItem],
) -> None:
    """
    1. 每个 condition 节点内 handle_id 不能重复（包括分支 handle_id 和 default_handle）
    2. 校验每个 condition 节点配置的所有分支 handle_id 和 default_handle，
    在画布中都必须有对应的出边（sourceHandle）。

    参数:
        nodes: 画布中的所有节点
        edges: 画布中的所有连线
        parsed_configs: 前面已校验通过的“节点ID -> 配置对象”字典
        errors: 错误收集列表
    返回:
        None（发现问题直接写入 errors）
    """
    # 获取全部已连接的条件节点的分支:[条件节点, set(已连接的分支 handle_id)]
    outgoing_handles: dict[str, set[str]] = defaultdict(set)
    for edge in edges:
        if edge.source_handle:
            outgoing_handles[edge.source].add(edge.source_handle)

    for node in nodes:
        if node.type != "condition":
            continue

        cfg = parsed_configs.get(node.id)
        if not isinstance(cfg, ConditionNodeConfig):
            continue

        # 获取此条件节点全部分支
        node_handles = Counter(
            [b.handle_id for b in cfg.branches] + [cfg.default_handle]
        )
        for handle, count in node_handles.items():
            if count > 1:
                errors.append(
                    ValidationErrorItem(
                        node_id=node.id,
                        field="config.branches",
                        message=f"条件分支 handle_id 重复：{handle}",
                    )
                )

        expected_handles = set(node_handles.keys())

        # 获取此条件节点已连接的分支
        actual_handles = outgoing_handles[node.id]
        # 获取此条件节点未连接的分支
        missing_handles = expected_handles - actual_handles

        for handle in sorted(missing_handles):
            errors.append(
                ValidationErrorItem(
                    node_id=node.id,
                    field="edges",
                    message=f"条件分支 {handle} 缺少连线",
                )
            )


def _check_start_counts(
    nodes: list[GraphNode], errors: list[ValidationError]
) -> GraphNode | None:
    """
    校验画布中必须有且仅有 1 个 start 节点

    参数:
        nodes: 画布中的所有节点列表
        errors: 错误收集列表（函数内直接 append 追加错误）

    返回:
        如果恰好有 1 个 start 节点则返回该节点对象；否则返回 None
    """
    start_nodes = [n for n in nodes if n.type == "start"]

    if len(start_nodes) == 0:
        errors.append(ValidationErrorItem(message="工作流缺少开始节点"))
    elif len(start_nodes) > 1:
        errors.append(ValidationErrorItem(message="工作流只能有 1 个开始节点"))

    return start_nodes[0] if len(start_nodes) == 1 else None


def _check_edges_and_reachability(
    edges: list[GraphEdge],
    node_map: dict[str, GraphNode],
    start_node: GraphNode | None,
    errors: list[ValidationErrorItem],
) -> dict[str, set[str]]:
    """
    边端点校验 + （source-target-source_handle）唯一性 + BFS 孤立节点检测：
    校验每条连线的起点和终点是否存在，构建邻接表，并从 start 节点出发做 BFS 检查是否存在不可达节点。

    参数:
        edges: 画布中的所有连线列表
        node_map: 节点 ID -> GraphNode 的映射字典
        start_node: 唯一的 start 节点对象；若缺少或多个 start 节点则为 None
        errors: 错误收集列表（发现问题时直接追加）

    返回:
        有向图邻接集合字典（key 为起点节点 ID，value 为下游节点 ID 集合）
        反向邻接集合字典（key 为终点节点 ID，value 为上游节点 ID 集合）
    """
    # 邻接表：key 是起点 node_id，value 是它直接连向的所有目标点 node_id 列表
    adjacency: dict[str, set[str]] = defaultdict(set)
    reverse_adjacency: dict[str, set[str]] = defaultdict(set)

    seen_edges: dict[tuple[str, str, str], GraphEdge] = {}
    for edge in edges:
        # souce-target-source_handle 唯一性校验
        if (edge.source, edge.target, edge.source_handle) in seen_edges:
            errors.append(
                ValidationErrorItem(
                    edge_id=edge.id,
                    message=f"连线重复：{edge.source} -> {edge.target} (sourceHandle={edge.source_handle})",
                )
            )
            continue
        seen_edges[(edge.source, edge.target, edge.source_handle)] = edge

        # 校验边的起点和终点是否真实存在
        if edge.source not in node_map:
            errors.append(
                ValidationErrorItem(
                    edge_id=edge.id,
                    message=f"连线 {edge.id} 的起点不存在: {edge.source}",
                )
            )
            continue
        if edge.target not in node_map:
            errors.append(
                ValidationErrorItem(
                    edge_id=edge.id,
                    message=f"连线 {edge.id} 的终点不存在: {edge.target}",
                )
            )
            continue

        # 建立邻接表
        adjacency[edge.source].add(edge.target)
        # Reverse反向
        reverse_adjacency[edge.target].add(edge.source)

    # 如果没有唯一 start 节点，就无法做“从 start 出发的可达性”遍历
    if start_node is None:
        return adjacency, reverse_adjacency

    # BFS（广度优先搜索）：从 start_node 出发，找出所有能走到的节点
    visited: set[str] = {start_node.id}
    queue: deque[str] = deque([start_node.id])
    while queue:
        # popleft() 从队头取出当前节点（先进先出 FIFO）
        curr = queue.popleft()
        for nxt in adjacency[curr]:
            if nxt not in visited:
                visited.add(nxt)
                queue.append(nxt)

    # 任何在 node_map 里却不在 visited 里的节点，都是孤立/不可达节点
    for node_id in node_map:
        if node_id not in visited:
            errors.append(
                ValidationErrorItem(
                    node_id=node_id, message="节点从开始节点不可达（孤立节点）"
                )
            )

    # 把建好的邻接集合返回给后面的判环规则复用，避免重复遍历 edges
    # 反向邻接集合表给变量校验用，BFS 判断变量是否可达
    return adjacency, reverse_adjacency


# 递归辅助函数：因为 config 里可能嵌套 dict（如 headers）或 list（如 branches -> conditions）
def _iter_strings(obj: Any):
    """
    递归遍历任意嵌套数据结构（str / dict / list），按需产出其中所有的字符串值。

    参数:
        obj: 待遍历的任意对象（通常为节点的 config 字典）

    返回:
        生成器，逐个 yield 遍历到的字符串
    """
    # isinstance() 判断运行时类型；yield 是 Python 生成器语法，按需逐个吐出字符串，省内存
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            # yield from 把子生成器的结果直接向上透传
            yield from _iter_strings(v)
    elif isinstance(obj, list):
        for item in obj:
            yield from _iter_strings(item)


def _check_template_refs(
    nodes: list[GraphNode],
    reverse_adjacency: dict[str, set[str]],
    conv_var_names: set[str],
    errors: list[ValidationErrorItem],
) -> None:
    """
    校验所有节点配置中的模板变量引用（如 {{start_1.query}}）：
    禁止引用节点自身，且被引用的目标节点 ID 必须存在于节点的上游节点中。

    参数:
        nodes: 画布中的所有节点列表
        reverse_adjacency: 反向邻接集合字典
        errors: 错误收集列表（发现非法引用时直接追加）

    返回:
        None
    """

    def _get_upstream_node_ids(node_id: str) -> set[str]:
        """
        沿着边反向 BFS，获取 node_id 的所有上游祖先节点（不含自身，且防环死循环）。

        参数:
            node_id: 当前节点 ID

        返回:
            上游节点 ID 集合（不含自身）
        """
        upstream: set[str] = set()
        queue = deque(reverse_adjacency.get(node_id, set()))
        while queue:
            curr = queue.popleft()
            if curr == node_id or curr in upstream:
                continue
            upstream.add(curr)
            queue.extend(reverse_adjacency.get(curr, set()))
        return upstream

    for node in nodes:
        node_upstream_ids = _get_upstream_node_ids(node.id)

        for text in _iter_strings(node.data.config):
            # findall 返回所有匹配到的元组列表，例如 [("start_1", "query"), ("sys", "workflow_id")]
            for ref_node_id, _field in TEMPLATE_REF_PATTERN.findall(text):
                # 系统全局变量（{{sys.workflow_id}} 等）在任意节点均可引用，只需校验字段名是否合法
                if ref_node_id == SYSTEM_NAMESPACE:
                    if _field not in SYSTEM_GLOBAL_FIELDS:
                        errors.append(
                            ValidationErrorItem(
                                node_id=node.id,
                                message=f"引用了不存在的系统全局变量: {{{{{ref_node_id}.{_field}}}}}",
                            )
                        )
                    continue
                # 会话变量（{{conversation.xxx}}）在任意节点均可引用，需校验是否已在画布中声明
                if ref_node_id == CONVERSATION_NAMESPACE:
                    top_field = _field.split(".")[0]
                    if top_field not in conv_var_names:
                        errors.append(
                            ValidationErrorItem(
                                node_id=node.id,
                                message=f"引用了未定义的会话变量: {{{{{ref_node_id}.{_field}}}}}",
                            )
                        )
                    continue
                # 默认用户输入变量（{{userinput.query}} / {{startinput.files}} 等）在任意节点均可直接引用
                if ref_node_id in (USER_INPUT_NAMESPACE, START_INPUT_NAMESPACE):
                    top_field = _field.split(".")[0]
                    if top_field not in INPUT_BUILTIN_FIELDS:
                        errors.append(
                            ValidationErrorItem(
                                node_id=node.id,
                                message=f"引用了不存在的输入变量: {{{{{ref_node_id}.{_field}}}}}",
                            )
                        )
                    continue
                if ref_node_id == node.id:
                    errors.append(
                        ValidationErrorItem(
                            node_id=node.id,
                            message=f"不能引用节点自身变量: {{{{{ref_node_id}.{_field}}}}}",
                        )
                    )
                # ref_node_id 仅存在本节点的上游节点中
                elif ref_node_id not in node_upstream_ids:
                    errors.append(
                        ValidationErrorItem(
                            node_id=node.id,
                            message=f"引用了不存在或不可达的节点: {ref_node_id}",
                        )
                    )
                # TODO: ref_field 是否在该节点输出的字段中


def _is_file_output_variable(
    ref_ns: str,
    ref_field: str,
    node_map: dict[str, GraphNode],
    parsed_configs: dict[str, BaseModel],
) -> bool:
    """
    判断模板引用 (ref_ns, ref_field) 是否指向一个「文件类型（file / array[file]）」变量。

    合法的文件类型来源：
    1. 内置上传附件：{{startinput.files}}
    2. 上游 HTTP 节点输出：{{http_x.files}}
    3. 上游 Start 节点透传的 files 字段，或声明为 file / array[file] 类型的入参

    参数:
        ref_ns: 引用命名空间（节点 ID 或保留命名空间如 startinput / sys）
        ref_field: 引用的字段名
        node_map: 画布所有节点的 ID -> GraphNode 映射
        parsed_configs: 已解析的节点配置映射

    返回:
        若该变量输出为文件类型则返回 True，否则返回 False
    """
    if ref_ns == START_INPUT_NAMESPACE and ref_field == "files":
        return True

    ref_node = node_map.get(ref_ns)
    if ref_node is None:
        return False

    if ref_node.type == "http" and ref_field == "files":
        return True

    if ref_node.type == "start":
        if ref_field == "files":
            return True
        start_cfg = parsed_configs.get(ref_ns)
        if isinstance(start_cfg, StartNodeConfig):
            for var in start_cfg.variables:
                if var.name == ref_field and var.type in ("file", "array[file]"):
                    return True

    return False


def _check_http_file_refs(
    nodes: list[GraphNode],
    node_map: dict[str, GraphNode],
    parsed_configs: dict[str, BaseModel],
    errors: list[ValidationErrorItem],
) -> None:
    """
    静态校验所有 HTTP 节点中的文件类型字段（body_type == "binary" 或 form-data 中 type == "file"）：
    强制约束其值必须是单一的文件类型变量引用（如 {{startinput.files}}），禁止填入普通文本或非文件变量。

    参数:
        nodes: 画布中的所有节点列表
        node_map: 节点 ID -> GraphNode 映射
        parsed_configs: 已通过 Pydantic 校验的节点配置字典
        errors: 错误收集列表（发现非法引用时直接追加）
    """
    for node in nodes:
        if node.type != "http":
            continue
        cfg = parsed_configs.get(node.id)
        if not isinstance(cfg, HttpNodeConfig):
            continue

        # 收集当前 HTTP 节点中所有要求「文件类型变量」的字段 (field_path, raw_value)
        file_fields: list[tuple[str, str]] = []
        if cfg.body_type == "binary":
            raw_val = str(cfg.body or "").strip() if cfg.body is not None else ""
            if raw_val:
                file_fields.append(("config.body", raw_val))
        elif cfg.body_type == "form-data" and isinstance(cfg.body, list):
            for idx, row in enumerate(cfg.body):
                if isinstance(row, dict) and row.get("type") == "file":
                    raw_val = str(row.get("value") or "").strip()
                    if raw_val:
                        file_fields.append((f"config.body.{idx}.value", raw_val))

        for field_path, raw_val in file_fields:
            # fullmatch 确保整个值恰好是单个 {{ns.field}} 变量引用，不允许混杂普通字符
            match = TEMPLATE_REF_PATTERN.fullmatch(raw_val)
            if match is None:
                errors.append(
                    ValidationErrorItem(
                        node_id=node.id,
                        field=field_path,
                        message=f"文件类型字段只能引用文件类型变量（如 {{{{startinput.files}}}}），当前值非法: {raw_val}",
                    )
                )
                continue
            ref_ns, ref_field = match.group(1), match.group(2)
            if not _is_file_output_variable(ref_ns, ref_field, node_map, parsed_configs):
                errors.append(
                    ValidationErrorItem(
                        node_id=node.id,
                        field=field_path,
                        message=f"文件类型字段只能引用输出为文件类型的变量，{{{{{ref_ns}.{ref_field}}}}} 不是文件类型",
                    )
                )
