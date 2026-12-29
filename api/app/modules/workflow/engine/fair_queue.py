"""
多租户公平调度队列（Fair Queueing，防 Noisy Neighbor 饿死其他租户）：
- 按 workspace_id 分桶，每个租户最多排队 10 个任务，超限直接抛 429 快速拒绝；
- 后台调度协程使用 Round-Robin（轮询）从每个有任务的租户桶各取 1 个，避免单个租户大批量请求霸占全部并发资源；
- 配合 Redis WorkflowConcurrencyLimiter，抢到槽位即以 Fire-and-Forget 方式异步执行工作流。
"""

import asyncio
import uuid
from collections import deque
from dataclasses import dataclass
from typing import Any

from app.core.response import BusinessError
from app.modules.workflow.engine.limiter import workflow_limiter
from app.modules.workflow.engine.runner import (
    execute_workflow_run,
    register_active_task,
)
from app.modules.workflow.engine.sse import SSEStream
from app.modules.workflow.engine.validator import GraphDSL

MAX_QUEUE_PER_WORKSPACE = 10


@dataclass
class QueuedWorkflowJob:
    run_id: uuid.UUID
    workspace_id: uuid.UUID
    workflow_id: uuid.UUID
    dsl: GraphDSL
    inputs: dict[str, Any]
    conversation_id: str | None = None
    conversation_variables: dict[str, Any] | None = None


class FairWorkflowQueue:
    """按 workspace_id 分桶 + Round-Robin 轮询的异步公平调度队列"""

    def __init__(self, max_per_workspace: int = MAX_QUEUE_PER_WORKSPACE) -> None:
        self._max_per_workspace = max_per_workspace
        # 租户分桶：workspace_id -> 该租户专属的 FIFO 任务队列
        self._buckets: dict[str, deque[QueuedWorkflowJob]] = {}
        # 活跃租户轮询环：保证每个租户轮流获得调度机会
        self._ring: deque[str] = deque()
        self._wakeup = asyncio.Event()
        self._worker_task: asyncio.Task[None] | None = None

    def enqueue(self, job: QueuedWorkflowJob) -> int:
        """
        将异步触发任务（如 Webhook/Cron）加入对应租户分桶。

        返回:
            入队后该租户当前排队数量
        异常:
            BusinessError(429): 该租户排队已达上限 10 个时快速拒绝
        """
        ws_key = str(job.workspace_id)
        bucket = self._buckets.get(ws_key)
        if bucket is None:
            bucket = deque()
            self._buckets[ws_key] = bucket

        if len(bucket) >= self._max_per_workspace:
            raise BusinessError(
                f"当前空间排队任务已达上限（{self._max_per_workspace} 个），请稍后重试",
                code=429,
            )

        was_empty = len(bucket) == 0
        bucket.append(job)
        if was_empty:
            self._ring.append(ws_key)

        # 唤醒后台调度协程立刻尝试派发
        self._wakeup.set()
        return len(bucket)

    def start(self) -> None:
        """在 FastAPI lifespan 启动后台公平调度协程"""
        if self._worker_task is None or self._worker_task.done():
            self._worker_task = asyncio.create_task(self._dispatch_loop())

    async def stop(self) -> None:
        """在 FastAPI lifespan 优雅停止调度协程"""
        if self._worker_task is not None and not self._worker_task.done():
            self._worker_task.cancel()
            try:
                await self._worker_task
            except asyncio.CancelledError:
                pass
        self._worker_task = None

    async def _dispatch_loop(self) -> None:
        """Round-Robin 轮询调度主循环"""
        while True:
            if not self._ring:
                self._wakeup.clear()
                await self._wakeup.wait()
                continue

            dispatched_any = False
            # 本轮最多扫描当前环里的每个租户一次，保证绝对公平
            for _ in range(len(self._ring)):
                ws_key = self._ring.popleft()
                bucket = self._buckets.get(ws_key)
                if not bucket:
                    self._buckets.pop(ws_key, None)
                    continue

                job = bucket[0]
                acquired = await workflow_limiter.acquire(
                    ws_key, str(job.workflow_id), str(job.run_id)
                )
                if acquired:
                    bucket.popleft()
                    dispatched_any = True
                    # 异步无连接触发（Fire-and-Forget）：使用静默 SSE 队列
                    sse = SSEStream()
                    task = asyncio.create_task(
                        execute_workflow_run(
                            run_id=job.run_id,
                            workspace_id=job.workspace_id,
                            workflow_id=job.workflow_id,
                            dsl=job.dsl,
                            inputs=job.inputs,
                            sse=sse,
                            conversation_id=job.conversation_id,
                            conversation_variables=job.conversation_variables,
                        )
                    )
                    register_active_task(job.run_id, task)

                # 若该租户桶里还有剩余任务，排到轮询环尾部等待下一轮
                if bucket:
                    self._ring.append(ws_key)
                else:
                    self._buckets.pop(ws_key, None)

            if not dispatched_any:
                # 所有待调度的工作流当前都满并发(3)，短暂退避后再试避免空转 CPU
                await asyncio.sleep(0.5)


# 全局公平调度队列单例
fair_workflow_queue = FairWorkflowQueue()
