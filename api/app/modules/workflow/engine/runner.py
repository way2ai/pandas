"""
工作流执行引擎 Runner

三大原则：
1. 短事务原则
2. 异步非阻塞写入 ES8 轨迹日志
3. finally: await sse.close() 兜底铁律

短事务：
    - 一次工作流可能跑 30~60 秒（在等 LLM 输出）。如果从头到尾捏着路由注入的 db 不放，并发一高数据库连接池瞬间就被占光！
    - 正确做法：用 AsyncSessionLocal() 开极短的独立事务

异步非阻塞写入 ES8 轨迹日志：
    - 通过 es_trace_storage.save_trace(...) 复用共享 httpx.AsyncClient 连接池直接 async/await 写入 ES8
    - 不阻塞事件循环，且写入失败时仅记录日志告警，绝不阻断 PG 终态回写与 SSE 关闭

finally: await sse.close() 兜底铁律
    - 无论工作流成功、节点报错、还是前端断开取消（asyncio.CancelledError）
    - finally 里必须调用 await sse.close()，否则前端的 SSE 连接会永远挂死！
"""

import asyncio
import datetime
import logging
import time
import uuid
from typing import Any

from langgraph.types import Command
from sqlalchemy import update

from app.extensions import cache
from app.extensions.checkpointer import get_checkpointer
from app.extensions.database import AsyncSessionLocal
from app.extensions.elasticsearch import es_trace_storage
from app.models.base import generate_uuid7
from app.models.workflow import WorkflowRun
from app.modules.workflow.engine.compiler import compile_graph
from app.modules.workflow.engine.limiter import workflow_limiter
from app.modules.workflow.engine.nodes import NodeContext
from app.modules.workflow.engine.sse import SSEStream
from app.modules.workflow.engine.validator import GraphDSL

logger = logging.getLogger(__name__)

# 敏感 HTTP 头名称集合（全小写匹配，对照 workflow.md 安全要求：落盘前自动打码）
SENSITIVE_KEYS = {"authorization", "cookie", "set-cookie", "x-api-key", "api-key"}
# 异常信息最大落库长度（4KB，防超长堆栈撑爆数据库字段）
MAX_ERROR_LEN = 4000

# 进程内活跃运行任务注册表：供 POST /runs/{run_id}/cancel 精准取消正在运行的协程
_active_tasks: dict[str, asyncio.Task[Any]] = {}


def register_active_task(run_id: uuid.UUID, task: asyncio.Task[Any]) -> None:
    """注册后台运行任务，并在任务完成时自动清理引用防内存泄露"""
    key = str(run_id)
    _active_tasks[key] = task
    task.add_done_callback(lambda _t: _active_tasks.pop(key, None))


def cancel_active_task(run_id: uuid.UUID) -> bool:
    """尝试取消正在运行中的后台协程；找到并触发取消返回 True，否则 False"""
    task = _active_tasks.get(str(run_id))
    if task is not None and not task.done():
        task.cancel()
        return True
    return False


def _mask_sensitive(obj: Any) -> Any:
    """递归遍历字典/列表，对敏感 Header 字段值打码为 '***'（不修改原对象）"""
    if isinstance(obj, dict):
        return {
            k: ("***" if k.lower() in SENSITIVE_KEYS else _mask_sensitive(v))
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [_mask_sensitive(item) for item in obj]
    return obj


async def _persist_trace_to_es(
    *,
    run_id: str,
    workspace_id: str,
    workflow_id: str,
    status: str,
    trace_events: list[dict[str, Any]],
    duration_ms: int,
    total_steps: int = 0,
    total_tokens_in: int = 0,
    total_tokens_out: int = 0,
    failed_node_id: str | None = None,
    error_message: str | None = None,
) -> str | None:
    """
    脱敏并异步写入节点运行轨迹到 Elasticsearch 8。
    兜底保护：若 ES8 临时不可用，仅记录错误日志并返回 None，避免阻断主流程回写 PG 终态和关闭 SSE。

    参数:
        run_id: 运行实例 ID
        workspace_id: 工作空间 ID
        workflow_id: 工作流 ID
        status: 运行状态
        trace_events: 原始节点轨迹事件列表
        duration_ms: 执行耗时（毫秒）
        total_steps: 总执行步数
        total_tokens_in: 总输入 Token 数
        total_tokens_out: 总输出 Token 数
        failed_node_id: 失败节点 ID
        error_message: 错误信息

    返回:
        写入成功时返回 ES8 定位键 "{index_name}/{run_id}"，写入失败时返回 None
    """
    masked_events = _mask_sensitive(trace_events)
    try:
        return await es_trace_storage.save_trace(
            run_id=run_id,
            workspace_id=workspace_id,
            workflow_id=workflow_id,
            status=status,
            events=masked_events,
            duration_ms=duration_ms,
            total_steps=total_steps,
            total_tokens_in=total_tokens_in,
            total_tokens_out=total_tokens_out,
            failed_node_id=failed_node_id,
            error_message=error_message[:MAX_ERROR_LEN] if error_message else None,
        )
    except Exception:
        logger.exception("写入 ES8 节点运行轨迹失败 run_id=%s", run_id)
        return None


async def create_run_record(
    *,
    workspace_id: uuid.UUID,
    workflow_id: uuid.UUID,
    inputs: dict[str, Any],
    run_id: uuid.UUID | None = None,
    version_id: uuid.UUID | None = None,
    trigger_type: str = "debug",
    end_user_id: str | None = None,
    conversation_id: str | None = None,
    status: str = "running",
) -> uuid.UUID:
    """
    独立短事务 1：工作流启动或入队前在 workflow_runs 表插入一条初始记录。

    参数:
        workspace_id: 所属工作空间 ID
        workflow_id: 工作流 ID
        inputs: 初始入参字典
        run_id: 可选外部预生成的 UUID7（未传时自动生成）
        version_id: 运行已发布版本时对应的版本快照 ID（调试草稿为 None）
        trigger_type: 触发来源（debug / published / api / webhook / cron）
        end_user_id: 终端调用方标识
        conversation_id: 多轮对话分组 ID
        status: 初始状态，同步/流式运行传 "running"，异步入队传 "queued"

    返回:
        新建运行实例的 UUID7（同时作为 run_id 与 LangGraph thread_id）
    """
    run_id = run_id or generate_uuid7()
    async with AsyncSessionLocal() as db:
        run = WorkflowRun(
            id=run_id,
            workspace_id=workspace_id,
            workflow_id=workflow_id,
            version_id=version_id,
            trigger_type=trigger_type,
            end_user_id=end_user_id,
            conversation_id=conversation_id,
            status=status,
            inputs=inputs,
        )
        db.add(run)
        await db.commit()
    return run_id


async def _mark_run_running(run_id: uuid.UUID) -> None:
    """
    独立短事务（异步任务开始消费时调用）：将 status='queued' 推进为 'running' 并刷新 started_at。

    参数:
        run_id: 运行实例 UUID
    """
    async with AsyncSessionLocal() as db:
        stmt = (
            update(WorkflowRun)
            .where(WorkflowRun.id == run_id, WorkflowRun.status == "queued")
            .values(
                status="running",
                started_at=datetime.datetime.now(datetime.UTC),
            )
        )
        await db.execute(stmt)
        await db.commit()


async def _finish_run_record(
    run_id: uuid.UUID,
    *,
    status: str,
    outputs: dict[str, Any] | None = None,
    interrupt_payload: dict[str, Any] | None = None,
    error_message: str | None = None,
    trace_object_key: str | None = None,
    total_steps: int = 0,
    total_tokens_in: int = 0,
    total_tokens_out: int = 0,
    duration_ms: int = 0,
    set_finished_at: bool = True,
) -> None:
    """
    独立短事务 2：工作流到达终态（succeeded / failed / cancelled）或挂起态（waiting_human）时回写状态。
    """
    async with AsyncSessionLocal() as db:
        # update(WorkflowRun).where(...).values(...) 直接发单条 UPDATE SQL，无需先 SELECT
        stmt = (
            update(WorkflowRun)
            .where(WorkflowRun.id == run_id)
            .values(
                status=status,
                outputs=outputs,
                interrupt_payload=interrupt_payload,
                error_message=error_message[:MAX_ERROR_LEN] if error_message else None,
                trace_object_key=trace_object_key,
                total_steps=total_steps,
                total_tokens_in=total_tokens_in,
                total_tokens_out=total_tokens_out,
                duration_ms=duration_ms,
                finished_at=datetime.datetime.now(datetime.UTC)
                if set_finished_at
                else None,
            )
        )
        await db.execute(stmt)
        await db.commit()


async def mark_run_failed(run_id: uuid.UUID, error_message: str) -> None:
    """
    将尚未开始执行的运行记录标记为 failed（例如 async 模式投递 RabbitMQ 失败时做状态补偿）。

    参数:
        run_id: 运行实例 UUID
        error_message: 失败原因描述
    """
    await _finish_run_record(
        run_id,
        status="failed",
        error_message=error_message,
        duration_ms=0,
    )


async def execute_workflow_run(
    *,
    run_id: uuid.UUID,
    workspace_id: uuid.UUID,
    workflow_id: uuid.UUID,
    dsl: GraphDSL,
    inputs: dict[str, Any],
    sse: SSEStream | None = None,
    conversation_id: str | None = None,
    conversation_variables: dict[str, Any] | None = None,
    resume_value: dict[str, Any] | None = None,
    is_retry: bool = False,
    mark_running: bool = False,
) -> dict[str, Any]:
    """
    统一工作流执行引擎（streaming / blocking / async 三种模式完全复用同一套内核）。

    设计要点：
    - 当 `sse` 为 `None`（blocking / async 模式）时，跳过 SSE 队列写入与 LLM chunk 回调，
      内存零额外负担，直接返回最终结构化结果字典；
    - 当 `mark_running=True`（RabbitMQ 异步消费者拉起执行）时，先将 PG 中 `queued` 推进为 `running`；
    - 无论成功、挂起、失败还是被取消，`finally` 必定释放 Redis 并发槽位并关闭 SSE 流。

    参数:
        run_id: 运行实例 UUID7（兼 LangGraph thread_id）
        workspace_id: 所属工作空间 UUID
        workflow_id: 工作流 UUID
        dsl: 校验通过的 GraphDSL 对象
        inputs: 传给 Start 节点的初始入参
        sse: 可选 SSE 推流器；传入时推送实时事件，传 None 时以静默非流式模式运行
        conversation_id: 可选多轮对话分组 ID
        conversation_variables: 本次请求传入/覆盖的会话变量
        resume_value: 人工审批恢复负载（仅 /resume 使用）
        is_retry: 是否从失败节点断点续跑（仅 /retry 使用）
        mark_running: 是否在执行开始前将状态由 queued 更新为 running

    返回:
        包含 run_id、conversation_id、status、outputs、interrupt_payload、
        error_message、failed_node_id、total_steps、total_tokens_in、
        total_tokens_out、total_cost_usd、duration_ms 的结果字典
    """
    # 局部变量
    ## 运行id
    run_id_str = str(run_id)
    workspace_id_str = str(workspace_id)
    workflow_id_str = str(workflow_id)
    ## 计时器
    t0 = time.perf_counter()
    ## 轨迹事件列表（写入 ES8）
    trace_events: list[dict[str, Any]] = []
    ## 统计字典
    stats = {"tokens_in": 0, "tokens_out": 0, "failed_node_id": None}

    # 统一 SSE 发送辅助函数：非流式模式（sse is None）直接跳过，避免无意义队列堆积
    async def _emit_sse(event: str, data: dict[str, Any]) -> None:
        if sse is not None:
            await sse.emit(event, data)

    # 事件监听 trace_events / stats / sse
    async def on_event(event: str, data: dict[str, Any]) -> None:
        # 1. 记录节点运行轨迹（后续落盘供“查看节点明细”使用）
        trace_events.append({"event": event, "ts": int(time.time()), "data": data})

        # 2. 如果节点完成了且带了 LLM usage，把输入/输出 token 累加到统计字典
        if event == "node_finished":
            usage = data.get("usage")
            if isinstance(usage, dict):
                stats["tokens_in"] += int(usage.get("prompt_tokens") or 0)
                stats["tokens_out"] += int(usage.get("completion_tokens") or 0)
        # 3. 如果节点失败了，记住是哪个节点挂的，最后放进 run_failed 事件里
        elif event == "node_failed":
            stats["failed_node_id"] = data.get("node_id")

        # 4. 流式模式下实时推进 SSE 队列给前端画布点亮
        await _emit_sse(event, data)

    # 仅在流式模式下挂载 LLM chunk 回调；blocking/async 模式传 None 省去逐字回调开销
    on_llm_chunk = None
    if sse is not None:

        async def _on_llm_chunk(node_id: str, chunk_type: str, delta: str) -> None:
            await sse.emit(
                "llm_chunk",
                {
                    "run_id": run_id_str,
                    "node_id": node_id,
                    "chunk_type": chunk_type,
                    "delta": delta,
                },
            )

        on_llm_chunk = _on_llm_chunk

    # 跑图 + 落盘 + 异常兜底 + finally 必关 SSE ---
    try:
        if mark_running:
            await _mark_run_running(run_id)

        await _emit_sse(
            "run_started",
            {
                "run_id": run_id_str,
                "conversation_id": conversation_id or "",
                "started_at": datetime.datetime.now(datetime.UTC).isoformat(),
            },
        )
        # 6 步：compile_graph  -> ainvoke -> save_json
        # -> _finish_run_record -> emit run_finished）

        # 1. 构造运行上下文并动态编译 LangGraph（挂载全局 PG Checkpointer）
        ctx = NodeContext(run_id=run_id_str, on_llm_chunk=on_llm_chunk)
        graph = compile_graph(
            dsl, ctx, on_event=on_event, checkpointer=get_checkpointer()
        )

        # 2. 执行整张工作流图：
        #    - 人工审批恢复：传 Command(resume=...)
        #    - 失败断点重试：传 None（LangGraph 自动从该 thread_id 最新快照继续跑，不重跑已成功上游！）
        #    - 首次运行：传初始 WorkflowState
        if resume_value is not None:
            graph_input: Any = Command(resume=resume_value)
        elif is_retry:
            graph_input = None
        else:
            # 合并会话变量（优先级：DSL 默认值 < Redis 已持久化对话值 < 本次请求传入值）
            # 若存在 conversation_id，则将合并结果写回 Redis，保证同一对话后续轮次自动生效！
            merged_conv: dict[str, Any] = {
                cv.name: cv.default_value for cv in dsl.conversation_variables
            }
            if conversation_id:
                persisted_conv = await cache.get_workflow_conversation_vars(
                    str(workspace_id), str(workflow_id), conversation_id
                )
                merged_conv.update(persisted_conv)
            if conversation_variables:
                for k, v in conversation_variables.items():
                    if v is not None:
                        merged_conv[k] = v
            if conversation_id and merged_conv:
                await cache.set_workflow_conversation_vars(
                    str(workspace_id), str(workflow_id), conversation_id, merged_conv
                )

            # 构造默认用户输入命名空间（同时暴露 userinput.query / startinput.files）
            builtin_input = {
                "query": inputs.get("query") if inputs.get("query") is not None else "",
                "files": inputs.get("files")
                if isinstance(inputs.get("files"), list)
                else [],
            }

            # 预置系统全局变量、会话变量与默认用户输入变量：
            # 1. 所有节点的 {{sys.*}} / {{conversation.*}} / {{userinput.query}} / {{startinput.files}}
            #    可直接复用 template.py 渲染逻辑；
            # 2. 存入 state 后会自动随 LangGraph Checkpointer 持久化，人工审批恢复/失败重试时仍可读取。
            graph_input = {
                "inputs": inputs,
                "node_outputs": {
                    "sys": {
                        "workflow_id": str(workflow_id),
                        "conversation_id": conversation_id or "",
                        "workflow_run_id": run_id_str,
                    },
                    "conversation": merged_conv,
                    "userinput": builtin_input,
                    "startinput": builtin_input,
                },
                "step_count": 0,
                "final_output": {},
            }
        final_state = await graph.ainvoke(
            graph_input,
            config={"configurable": {"thread_id": run_id_str}},
        )

        # 2.5 检查是否因人工介入节点 interrupt() 而挂起：
        # 挂起时保存快照与 waiting_human 状态、推送 human_interrupt，随后 finally 立刻释放并发槽位！
        interrupts = final_state.get("__interrupt__")
        if interrupts:
            raw_val = getattr(interrupts[0], "value", interrupts[0])
            payload = raw_val if isinstance(raw_val, dict) else {"prompt": str(raw_val)}
            duration_ms = int((time.perf_counter() - t0) * 1000)
            trace_key = await _persist_trace_to_es(
                run_id=run_id_str,
                workspace_id=workspace_id_str,
                workflow_id=workflow_id_str,
                status="waiting_human",
                trace_events=trace_events,
                duration_ms=duration_ms,
                total_steps=final_state.get("step_count", 0),
                total_tokens_in=stats["tokens_in"],
                total_tokens_out=stats["tokens_out"],
            )
            await _finish_run_record(
                run_id,
                status="waiting_human",
                interrupt_payload=payload,
                trace_object_key=trace_key,
                total_steps=final_state.get("step_count", 0),
                total_tokens_in=stats["tokens_in"],
                total_tokens_out=stats["tokens_out"],
                duration_ms=duration_ms,
                set_finished_at=False,
            )
            await _emit_sse("human_interrupt", {"run_id": run_id_str, **payload})
            return {
                "run_id": run_id_str,
                "conversation_id": conversation_id,
                "status": "waiting_human",
                "outputs": None,
                "interrupt_payload": payload,
                "error_message": None,
                "failed_node_id": None,
                "total_steps": final_state.get("step_count", 0),
                "total_tokens_in": stats["tokens_in"],
                "total_tokens_out": stats["tokens_out"],
                "total_cost_usd": "0",
                "duration_ms": duration_ms,
            }

        # 3. 汇总耗时与最终输出（如果没有 end 节点导致 final_output 为空，则兜底返回业务节点输出，过滤内置命名空间）
        duration_ms = int((time.perf_counter() - t0) * 1000)
        final_outputs = final_state["final_output"] or {
            k: v
            for k, v in final_state["node_outputs"].items()
            if k not in ("sys", "conversation", "userinput", "startinput")
        }

        # 4. 敏感头脱敏后，异步写入 Elasticsearch 8（同时索引节点耗时、Token 与 IK 中文全文检索内容）
        trace_key = await _persist_trace_to_es(
            run_id=run_id_str,
            workspace_id=workspace_id_str,
            workflow_id=workflow_id_str,
            status="succeeded",
            trace_events=trace_events,
            duration_ms=duration_ms,
            total_steps=final_state["step_count"],
            total_tokens_in=stats["tokens_in"],
            total_tokens_out=stats["tokens_out"],
        )

        # 5. 短事务回写 PG 终态
        await _finish_run_record(
            run_id,
            status="succeeded",
            outputs=final_outputs,
            trace_object_key=trace_key,
            total_steps=final_state["step_count"],
            total_tokens_in=stats["tokens_in"],
            total_tokens_out=stats["tokens_out"],
            duration_ms=duration_ms,
        )

        # 6. 推送 run_finished 事件给前端展示最终结果与总消耗
        result_payload: dict[str, Any] = {
            "run_id": run_id_str,
            "conversation_id": conversation_id,
            "status": "succeeded",
            "outputs": final_outputs,
            "interrupt_payload": None,
            "error_message": None,
            "failed_node_id": None,
            "total_steps": final_state["step_count"],
            "total_tokens_in": stats["tokens_in"],
            "total_tokens_out": stats["tokens_out"],
            "total_cost_usd": "0",
            "duration_ms": duration_ms,
        }
        await _emit_sse(
            "run_finished",
            {
                "run_id": run_id_str,
                "outputs": final_outputs,
                "total_steps": final_state["step_count"],
                "total_tokens_in": stats["tokens_in"],
                "total_tokens_out": stats["tokens_out"],
                "total_cost_usd": "0",
                "duration_ms": duration_ms,
            },
        )
        return result_payload
    except asyncio.CancelledError:
        duration_ms = int((time.perf_counter() - t0) * 1000)
        trace_key = None
        if trace_events:
            trace_key = await _persist_trace_to_es(
                run_id=run_id_str,
                workspace_id=workspace_id_str,
                workflow_id=workflow_id_str,
                status="cancelled",
                trace_events=trace_events,
                duration_ms=duration_ms,
                total_tokens_in=stats["tokens_in"],
                total_tokens_out=stats["tokens_out"],
            )
        await _finish_run_record(
            run_id,
            status="cancelled",
            trace_object_key=trace_key,
            duration_ms=duration_ms,
        )
        # 必须 re-raise asyncio.CancelledError，
        # 否则 Uvicorn 不会感知到前端断连，后台任务就不会被取消
        # 这里只是做部分处理，真正的取消逻辑在 router.py 的 event_generator() 里
        raise
    # 顶层工作流执行兜底：任意节点异常都必须落库 failed 并推送 run_failed 事件
    except Exception as exc:  # noqa: BLE001
        duration_ms = int((time.perf_counter() - t0) * 1000)
        trace_key = await _persist_trace_to_es(
            run_id=run_id_str,
            workspace_id=workspace_id_str,
            workflow_id=workflow_id_str,
            status="failed",
            trace_events=trace_events,
            duration_ms=duration_ms,
            total_tokens_in=stats["tokens_in"],
            total_tokens_out=stats["tokens_out"],
            failed_node_id=stats["failed_node_id"],
            error_message=str(exc),
        )
        await _finish_run_record(
            run_id,
            status="failed",
            error_message=str(exc),
            trace_object_key=trace_key,
            total_tokens_in=stats["tokens_in"],
            total_tokens_out=stats["tokens_out"],
            duration_ms=duration_ms,
        )
        await _emit_sse(
            "run_failed",
            {
                "run_id": run_id_str,
                "error": str(exc),
                "failed_node_id": stats["failed_node_id"],
            },
        )
        return {
            "run_id": run_id_str,
            "conversation_id": conversation_id,
            "status": "failed",
            "outputs": None,
            "interrupt_payload": None,
            "error_message": str(exc)[:MAX_ERROR_LEN],
            "failed_node_id": stats["failed_node_id"],
            "total_steps": 0,
            "total_tokens_in": stats["tokens_in"],
            "total_tokens_out": stats["tokens_out"],
            "total_cost_usd": "0",
            "duration_ms": duration_ms,
        }
    finally:
        # 无论成功 / 失败 / 取消，必定释放 Redis 并发槽位并关闭 SSE 队列
        await workflow_limiter.release(str(workspace_id), str(workflow_id), run_id_str)
        if sse is not None:
            await sse.close()
