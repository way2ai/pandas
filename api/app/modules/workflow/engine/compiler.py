import asyncio
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable
from typing import Any

# LangGraph 核心图构造器、起止哨兵与人工中断异常
from langgraph.errors import GraphInterrupt
from langgraph.graph import END, START, StateGraph

from app.modules.workflow.engine.nodes import NODE_REGISTRY, BaseNode, NodeContext
from app.modules.workflow.engine.state import WorkflowState
from app.modules.workflow.engine.validator import GraphDSL, GraphEdge, GraphNode

# 统一事件回调类型：(event_type, payload) -> None，Step 5 会直接把 SSE 推送函数传进来
EventCallback = Callable[[str, dict[str, Any]], Awaitable[None]]

# 单次运行最大节点步数硬上限（对照 workflow.md）
MAX_STEPS = 50


def _make_node_runner(
    node: GraphNode,
    node_instance: BaseNode,
    ctx: NodeContext,
    on_event: EventCallback | None,
):
    """
    节点执行包装器工厂（通过独立函数作用域避免 Python 循环闭包延迟绑定坑）。

    参数:
        node: DSL 节点定义（用于读取 id 和 type）
        node_instance: 已实例化的 BaseNode 子类对象
        ctx: 节点运行上下文（含 run_id、on_llm_chunk）
        on_event: 可选事件回调，用于推送 node_started / node_finished / node_failed

    返回:
        符合 LangGraph 节点签名的异步函数 (WorkflowState) -> dict[str, Any]
    """

    async def _run(state: WorkflowState) -> dict[str, Any]:
        # 1. 拦截超过 50 步的异常运行
        current_step = state["step_count"] + 1
        if current_step > MAX_STEPS:
            raise RuntimeError(f"工作流执行步数超过上限 {MAX_STEPS}")

        # 2. 推送节点开始事件，并用 perf_counter() 记录高精度单调时钟（比 time.time() 更适合算耗时）
        if on_event is not None:
            await on_event(
                "node_started",
                {
                    "run_id": ctx.run_id,
                    "node_id": node.id,
                    "node_type": node.type,
                    "step_index": current_step,
                },
            )

        timeout_sec = float(node.data.config.get("timeout_sec") or 60)
        max_retries = int(node.data.config.get("retry_count") or 0)
        t0 = time.perf_counter()
        try:
            # 3. 执行节点核心逻辑
            # output = await node_instance.execute(state, ctx)

            async with ctx.node_semaphore:
                last_exc: Exception | None = None
                for attempt in range(max_retries + 1):
                    try:
                        # 节点级硬超时保护：超过 timeout_sec 自动抛出 TimeoutError
                        output = await asyncio.wait_for(
                            node_instance.execute(state, ctx), timeout=timeout_sec
                        )
                        break
                    except GraphInterrupt:
                        # 人工介入挂起是正常流程中断，绝不重试也绝不推 node_failed，直接原样向上抛出给 LangGraph 存断点！
                        raise
                    except Exception as exc:
                        last_exc = exc
                        if attempt < max_retries:
                            # 指数退避等待：第 1 次等 0.5s，第 2 次等 1.0s，第 3 次等 2.0s，防打爆下游
                            await asyncio.sleep(0.5 * (2**attempt))
                        else:
                            raise last_exc
        except GraphInterrupt:
            raise
        except Exception as exc:
            # 节点失败时先推 node_failed 事件，再原样 raise 让 LangGraph 中止流程
            if on_event is not None:
                await on_event(
                    "node_failed",
                    {
                        "run_id": ctx.run_id,
                        "node_id": node.id,
                        "error": str(exc),
                        "is_timeout": isinstance(exc, TimeoutError),
                    },
                )
            raise

        # 4. 计算毫秒耗时并推送节点完成事件
        duration_ms = int((time.perf_counter() - t0) * 1000)
        if on_event is not None:
            await on_event(
                "node_finished",
                {
                    "run_id": ctx.run_id,
                    "node_id": node.id,
                    "step_index": current_step,
                    "outputs": output,
                    "duration_ms": duration_ms,
                    "usage": output.get("usage"),
                },
            )

        # 5. 返回 LangGraph 状态增量（由 state.py 的 Reducer 自动合并与累加）
        update: dict[str, Any] = {
            "node_outputs": {node.id: output},
            "step_count": 1,
        }
        if node.type == "end":
            update["final_output"] = output
        return update

    return _run


def _make_condition_router(node_id: str) -> Callable[[WorkflowState], str]:
    """
    为 condition 节点生成 LangGraph 条件路由函数。

    参数:
        node_id: condition 节点的 ID

    返回:
        接收 WorkflowState 并返回命中分支 handle_id 的同步函数
    """

    def _route(state: WorkflowState) -> str:
        # ConditionNode.execute() 的输出固定为 {"matched_branch": handle_id}
        return state["node_outputs"][node_id]["matched_branch"]

    return _route


def compile_graph(
    dsl: GraphDSL,
    ctx: NodeContext,
    on_event: EventCallback | None = None,
    checkpointer: Any = None,
):
    """
    将校验通过的 GraphDSL 动态编译为可执行的 LangGraph 编译图。

    参数:
        dsl: 静态校验通过的画布 DSL 模型（包含 nodes 和 edges）
        ctx: 节点运行上下文（含 run_id、on_llm_chunk）
        on_event: 可选事件回调，用于推送节点运行生命周期事件

    返回:
        LangGraph 编译后的可执行图对象（支持 await graph.ainvoke(...)）
    """
    # 1. 创建 LangGraph 状态图构造器，绑定我们定义的 WorkflowState
    builder = StateGraph(WorkflowState)
    start_node_id: str | None = None

    # 2. 注册所有节点（时间复杂度 O(V)）
    for node in dsl.nodes:
        # 从注册表按 node.type 取出对应的节点类（如 StartNode），再加括号实例化
        node_cls = NODE_REGISTRY[node.type]
        node_instance = node_cls(node.id, node.data.config)

        # 用工厂函数包一层，生成符合 LangGraph 签名的异步执行函数 _run(state)
        runner = _make_node_runner(node, node_instance, ctx, on_event)
        builder.add_node(node.id, runner)

        # 记下唯一的 start 节点 ID，下面用来连 START 入口边
        if node.type == "start":
            start_node_id = node.id

    if start_node_id is None:
        raise ValueError("工作流缺少 start 节点，无法编译")

    # 3. 连接起点 START -> start 节点
    builder.add_edge(START, start_node_id)

    # 预先把所有边按起点分组，避免后面双重循环（时间复杂度 O(E)）
    edges_by_source: dict[str, list[GraphEdge]] = defaultdict(list)
    for edge in dsl.edges:
        edges_by_source[edge.source].append(edge)

    # 4. 为每个节点连接出边（普通边 / 条件分支边 / 终点 END）
    for node in dsl.nodes:
        out_edges = edges_by_source[node.id]

        # 情况 A：没有任何出边（end 节点，或没有 end 时的最后一个末尾节点）-> 连向 END 结束
        if not out_edges:
            builder.add_edge(node.id, END)
            continue

        # 情况 B：条件分支节点 -> 构造 {handle_id: target_node_id} 路由表并加条件边
        if node.type == "condition":
            path_map = {e.source_handle: e.target for e in out_edges if e.source_handle}
            builder.add_conditional_edges(
                node.id,
                _make_condition_router(node.id),
                path_map,
            )
            continue

        # 情况 C：普通节点 -> 逐条添加有向边（若有多条出边，LangGraph 自动并行执行）
        for edge in out_edges:
            builder.add_edge(node.id, edge.target)

    # 5. 编译并返回可执行图（传入 checkpointer 后，每走一步都会按 thread_id 自动持久化快照）
    return builder.compile(checkpointer=checkpointer)
