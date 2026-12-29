"""
RabbitMQ 异步任务队列与 Webhook 回调模块（基于 aio-pika）

职责：
1. 为工作流 `response_mode="async"` 提供持久化消息投递（Producer）与后台异步消费（Consumer）；
2. 消息体保持轻量化（仅传 run_id、workflow_id、inputs、callback_url 等元信息，不塞大体积画布 DSL），
   消费端再按 version_id / draft_graph 加载最新可执行 DSL；
3. 任务到达终态或挂起态后，若调用方配置了 callback_url，自动推送带可选 HMAC-SHA256 签名的 Webhook 回调。
"""

import asyncio
import dataclasses
import hashlib
import hmac
import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import aio_pika
import httpx
from aio_pika import DeliveryMode, Message
from aio_pika.abc import (
    AbstractIncomingMessage,
    AbstractQueue,
    AbstractRobustChannel,
    AbstractRobustConnection,
)

from app.configs.settings import settings
from app.core.response import BusinessError

logger = logging.getLogger(__name__)

# 异步任务消费处理函数类型签名：接收解析后的 WorkflowAsyncJob，返回 None
AsyncJobHandler = Callable[["WorkflowAsyncJob"], Awaitable[None]]


@dataclass
class WorkflowAsyncJob:
    """
    RabbitMQ 中流转的工作流异步执行任务载荷。

    使用 @dataclass 自动生成 __init__ 与 dataclasses.asdict 序列化支持，
    字段全为 JSON 原生基础类型（str / dict / None），方便跨进程可靠反序列化。
    """

    run_id: str
    workspace_id: str
    workflow_id: str
    version_id: str | None
    mode: str
    inputs: dict[str, Any]
    conversation_id: str | None = None
    conversation_variables: dict[str, Any] = field(default_factory=dict)
    callback_url: str | None = None
    callback_secret: str | None = None

    def to_bytes(self) -> bytes:
        """
        将任务对象序列化为 UTF-8 JSON 字节串，供 AMQP Message body 使用。

        返回:
            UTF-8 编码的 JSON 字节串
        """
        return json.dumps(
            dataclasses.asdict(self),
            ensure_ascii=False,
        ).encode("utf-8")

    @classmethod
    def from_bytes(cls, raw: bytes) -> WorkflowAsyncJob:
        """
        从 RabbitMQ 消息体反序列化还原 WorkflowAsyncJob 实例。

        参数:
            raw: AMQP 消息原始字节串

        返回:
            还原后的 WorkflowAsyncJob 对象
        """
        data = json.loads(raw.decode("utf-8"))
        return cls(
            run_id=str(data["run_id"]),
            workspace_id=str(data["workspace_id"]),
            workflow_id=str(data["workflow_id"]),
            version_id=data.get("version_id"),
            mode=str(data.get("mode", "published")),
            inputs=data.get("inputs") or {},
            conversation_id=data.get("conversation_id"),
            conversation_variables=data.get("conversation_variables") or {},
            callback_url=data.get("callback_url"),
            callback_secret=data.get("callback_secret"),
        )


def build_webhook_signature(raw_body: bytes, secret: str) -> str:
    """
    使用 HMAC-SHA256 对回调请求体生成签名，方便调用方校验回调来源与防篡改。

    参数:
        raw_body: 原始 UTF-8 JSON 字节串
        secret: 调用方提供的 callback_secret

    返回:
        形如 "sha256=<64位十六进制摘要>" 的签名字符串
    """
    digest = hmac.new(
        secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    return f"sha256={digest}"


async def deliver_webhook_callback(
    *,
    callback_url: str,
    payload: dict[str, Any],
    callback_secret: str | None = None,
    max_attempts: int = 3,
    client: httpx.AsyncClient | None = None,
) -> bool:
    """
    向调用方提供的 callback_url 推送异步工作流执行结果（支持指数退避重试与 HMAC-SHA256 签名）。

    重试策略：
    - 返回 2xx 视为投递成功，立刻结束；
    - 返回 4xx 属于客户端配置/鉴权问题，不重试；
    - 返回 5xx 或发生网络超时/连接异常时，按 0.5s -> 1.5s 退避重试，最多 max_attempts 次。

    参数:
        callback_url: 调用方接收结果的 HTTP/HTTPS 地址
        payload: 回调事件 JSON 载荷字典
        callback_secret: 可选签名密钥，传入时附加 X-Way2ai-Signature 请求头
        max_attempts: 最大投递尝试次数（默认 3 次）
        client: 可选注入的 httpx.AsyncClient（用于单元测试注入 MockTransport）

    返回:
        投递成功返回 True，全部重试耗尽仍失败返回 False
    """
    raw_body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
    headers: dict[str, str] = {
        "Content-Type": "application/json",
        "X-Way2ai-Event": "workflow.run.completed",
    }
    if callback_secret:
        headers["X-Way2ai-Signature"] = build_webhook_signature(
            raw_body, callback_secret
        )

    owns_client = client is None
    http_client = client or httpx.AsyncClient(
        timeout=settings.WORKFLOW_CALLBACK_TIMEOUT_SECONDS
    )
    try:
        for attempt in range(1, max_attempts + 1):
            try:
                resp = await http_client.post(
                    callback_url,
                    content=raw_body,
                    headers=headers,
                )
                if 200 <= resp.status_code < 300:
                    return True
                if 400 <= resp.status_code < 500:
                    logger.warning(
                        "Webhook 回调返回 4xx（不重试）url=%s status=%s",
                        callback_url,
                        resp.status_code,
                    )
                    return False
                logger.warning(
                    "Webhook 回调返回 5xx（第 %d/%d 次）url=%s status=%s",
                    attempt,
                    max_attempts,
                    callback_url,
                    resp.status_code,
                )
            except httpx.HTTPError as exc:
                logger.warning(
                    "Webhook 回调网络异常（第 %d/%d 次）url=%s err=%s",
                    attempt,
                    max_attempts,
                    callback_url,
                    exc,
                )

            if attempt < max_attempts:
                # 轻量退避等待，避免瞬时抖动连续打挂目标服务
                await asyncio.sleep(0.5 * (3 ** (attempt - 1)))
        return False
    finally:
        if owns_client:
            await http_client.aclose()


class WorkflowRabbitMQBroker:
    """
    基于 aio-pika 的 RabbitMQ 持久化工作流异步队列客户端。

    关键设计：
    - 使用 connect_robust：底层支持断线自动重连并恢复队列声明；
    - 队列 durable=True + 消息 DeliveryMode.PERSISTENT：RabbitMQ 重启后未消费任务不丢失；
    - 设置 prefetch_count 限制单 Worker 并行拉取数量，配合 Redis 并发槽位防雪崩。
    """

    def __init__(
        self,
        amqp_url: str | None = None,
        queue_name: str | None = None,
        prefetch_count: int | None = None,
    ) -> None:
        self._amqp_url = amqp_url or settings.RABBITMQ_URL
        self._queue_name = queue_name or settings.RABBITMQ_WORKFLOW_QUEUE
        self._prefetch_count = prefetch_count or settings.RABBITMQ_PREFETCH_COUNT
        self._connection: AbstractRobustConnection | None = None
        self._channel: AbstractRobustChannel | None = None
        self._queue: AbstractQueue | None = None
        self._consumer_tag: str | None = None
        self._handler: AsyncJobHandler | None = None
        # 用异步锁防止并发请求同时触发多次重复建连
        self._connect_lock = asyncio.Lock()

    async def connect(self) -> None:
        """
        建立 RabbitMQ 持久连接并声明持久化队列（幂等操作，已连接时直接返回）。
        """
        async with self._connect_lock:
            if (
                self._connection is not None
                and not self._connection.is_closed
                and self._channel is not None
                and not self._channel.is_closed
                and self._queue is not None
            ):
                return

            self._connection = await aio_pika.connect_robust(self._amqp_url)
            self._channel = await self._connection.channel()
            # QoS 限流：限制当前消费者最多同时持有 N 条未确认（unacked）消息
            await self._channel.set_qos(prefetch_count=self._prefetch_count)
            # durable=True：队列元数据持久化到磁盘，Broker 重启不丢队列
            self._queue = await self._channel.declare_queue(
                self._queue_name, durable=True
            )

    async def publish(self, job: WorkflowAsyncJob) -> None:
        """
        将异步工作流任务发布到 RabbitMQ 持久化队列。

        若 RabbitMQ 当前未连接会自动尝试建立连接；若连接或投递失败，
        直接抛出 503 BusinessError，不做本地内存队列降级。

        参数:
            job: 待投递的 WorkflowAsyncJob 任务对象

        异常:
            BusinessError(503): RabbitMQ 不可用或消息发布失败
        """
        try:
            await self.connect()
            assert self._channel is not None
            message = Message(
                body=job.to_bytes(),
                content_type="application/json",
                delivery_mode=DeliveryMode.PERSISTENT,
                message_id=job.run_id,
            )
            # 使用 RabbitMQ 默认直连交换机（default_exchange），routing_key 直接等于队列名
            await self._channel.default_exchange.publish(
                message,
                routing_key=self._queue_name,
            )
        except Exception as exc:
            logger.exception("发布异步工作流任务到 RabbitMQ 失败 run_id=%s", job.run_id)
            raise BusinessError(
                "异步任务队列（RabbitMQ）暂不可用，请稍后重试",
                code=503,
            ) from exc

    async def start_consumer(self, handler: AsyncJobHandler) -> None:
        """
        启动 RabbitMQ 后台消费者，收到消息后交由 handler 异步执行。

        参数:
            handler: 实际消费并执行工作流的异步回调函数
        """
        self._handler = handler
        await self.connect()
        assert self._queue is not None
        if self._consumer_tag is not None:
            return

        async def _on_message(message: AbstractIncomingMessage) -> None:
            # 使用 manual ack 模式：仅在任务真正处理完（或消息体格式损坏不可恢复）时确认，
            # 防止进程异常崩溃导致未完成任务静默丢失
            try:
                job = WorkflowAsyncJob.from_bytes(message.body)
            except Exception:
                logger.exception("RabbitMQ 消息反序列化失败，直接丢弃畸形消息")
                await message.ack()
                return

            try:
                await handler(job)
                await message.ack()
            except _RetryLaterError:
                # 当前工作流并发槽位已满：短暂退避后重新放回队列尾部，避免空转打满 CPU
                await asyncio.sleep(0.5)
                await message.nack(requeue=True)
            except Exception:
                # handler 内部已兜底落库 failed，此处记录日志并 ack 防止毒消息无限循环重试
                logger.exception(
                    "消费 RabbitMQ 异步工作流任务发生未预期异常 run_id=%s", job.run_id
                )
                await message.ack()

        self._consumer_tag = await self._queue.consume(_on_message)
        logger.info(
            "RabbitMQ 工作流异步消费者已启动 queue=%s prefetch=%d",
            self._queue_name,
            self._prefetch_count,
        )

    async def close(self) -> None:
        """优雅关闭消费者、Channel 与 AMQP 连接（在 FastAPI lifespan 关闭阶段调用）。"""
        try:
            if self._queue is not None and self._consumer_tag is not None:
                await self._queue.cancel(self._consumer_tag)
        except Exception:
            logger.debug("取消 RabbitMQ 消费者时忽略关闭异常", exc_info=True)
        finally:
            self._consumer_tag = None

        try:
            if self._channel is not None and not self._channel.is_closed:
                await self._channel.close()
        except Exception:
            logger.debug("关闭 RabbitMQ Channel 时忽略异常", exc_info=True)
        finally:
            self._channel = None
            self._queue = None

        try:
            if self._connection is not None and not self._connection.is_closed:
                await self._connection.close()
        except Exception:
            logger.debug("关闭 RabbitMQ Connection 时忽略异常", exc_info=True)
        finally:
            self._connection = None


class _RetryLaterError(Exception):
    """内部控制异常：当单工作流并发槽位暂满时，通知消费者短暂退避并 requeue 消息。"""


async def process_async_workflow_job(job: WorkflowAsyncJob) -> None:
    """
    RabbitMQ 消费者核心任务处理器：
    1. 检查运行记录是否已被主动取消（若已取消则直接跳过）；
    2. 抢占单工作流 Redis 并发槽位（槽位满时抛 _RetryLaterError 触发退避重入队）；
    3. 加载可执行 DSL 并复用 runner.execute_workflow_run(..., sse=None) 执行；
    4. 执行完成后若配置了 callback_url，异步推送结果 Webhook 回调。

    参数:
        job: 从 RabbitMQ 消费到的 WorkflowAsyncJob 对象
    """
    # 局部延迟导入，避免 extensions 层与 modules.workflow 层在模块加载期产生循环依赖
    from app.modules.workflow import service as workflow_service
    from app.modules.workflow.engine.limiter import workflow_limiter
    from app.modules.workflow.engine.runner import (
        execute_workflow_run,
        register_active_task,
    )

    run_uuid = uuid.UUID(job.run_id)
    workspace_uuid = uuid.UUID(job.workspace_id)
    workflow_uuid = uuid.UUID(job.workflow_id)
    version_uuid = uuid.UUID(job.version_id) if job.version_id else None

    # 1. 若任务在排队期间已被用户调用 /cancel 取消，直接跳过执行
    current_status = await workflow_service.get_run_status(run_uuid)
    if current_status == "cancelled":
        logger.info("异步任务排队期间已被取消，跳过执行 run_id=%s", job.run_id)
        return

    # 2. 抢占单工作流并发槽位（最多 3 个同时运行），满槽则退避重入队
    acquired = await workflow_limiter.acquire(
        job.workspace_id, job.workflow_id, job.run_id
    )
    if not acquired:
        raise _RetryLaterError()

    try:
        # 3. 加载并校验可执行 DSL（若版本/工作流已删除则释放槽位并标记失败）
        dsl = await workflow_service.load_dsl_for_async_job(
            workspace_id=workspace_uuid,
            workflow_id=workflow_uuid,
            version_id=version_uuid,
            mode=job.mode,
        )
    except Exception:
        await workflow_limiter.release(job.workspace_id, job.workflow_id, job.run_id)
        raise

    # 4. 注册活跃任务（支持 /cancel 在运行中精准取消）并复用核心 runner（sse=None 零流式内存开销）
    current_task = asyncio.current_task()
    if current_task is not None:
        register_active_task(run_uuid, current_task)

    result = await execute_workflow_run(
        run_id=run_uuid,
        workspace_id=workspace_uuid,
        workflow_id=workflow_uuid,
        dsl=dsl,
        inputs=job.inputs,
        sse=None,
        conversation_id=job.conversation_id,
        conversation_variables=job.conversation_variables,
        mark_running=True,
    )

    # 5. 若调用方指定了 Webhook 回调地址，推送最终结果
    if job.callback_url:
        callback_payload = {
            "event": "workflow.run.completed",
            "workflow_id": job.workflow_id,
            **result,
        }
        await deliver_webhook_callback(
            callback_url=job.callback_url,
            payload=callback_payload,
            callback_secret=job.callback_secret,
        )


# 全局 RabbitMQ Broker 单例
workflow_rabbitmq = WorkflowRabbitMQBroker()


async def init_rabbitmq() -> None:
    """
    在 FastAPI lifespan 启动阶段初始化 RabbitMQ 连接并启动异步工作流消费者。

    若本地开发尚未启动 RabbitMQ 容器，仅记录告警日志而不阻断应用启动
    （streaming/blocking 模式仍可正常使用；调用 async 模式时会明确返回 503）。
    """
    try:
        await workflow_rabbitmq.start_consumer(process_async_workflow_job)
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "RabbitMQ 初始化连接失败（async 模式在 RabbitMQ 就绪前将返回 503）: %s",
            exc,
        )


async def close_rabbitmq() -> None:
    """在 FastAPI lifespan 关闭阶段优雅断开 RabbitMQ 消费者与连接。"""
    await workflow_rabbitmq.close()
