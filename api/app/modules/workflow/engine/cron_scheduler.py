"""
工作流 Cron 定时触发器调度引擎（croniter + Redis 分钟级分布式防重锁 + RabbitMQ）

核心设计思想（调度与执行彻底解耦）：
1. 调度器只负责轻量扫描到期触发器 -> 抢占 Redis 分布式防重锁 -> 推进 next_run_at -> 投递轻量任务到 RabbitMQ；
2. 实际工作流执行完全复用 RabbitMQ 消费者 `process_async_workflow_job` 与 `runner.py`，
   避免整点惊群打爆事件循环和数据库连接池，且任务持久化不丢失；
3. 支持时区解释（默认 Asia/Shanghai），让用户配置的 `0 9 * * *` 严格按北京时间早 9 点触发。
"""

import asyncio
import datetime
import logging
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from croniter import croniter
from sqlalchemy import select

from app.configs.settings import settings
from app.core.response import BusinessError
from app.extensions import cache
from app.extensions.database import AsyncSessionLocal
from app.extensions.rabbitmq import WorkflowAsyncJob, workflow_rabbitmq
from app.models.base import generate_uuid7
from app.models.workflow import Workflow, WorkflowTrigger
from app.modules.workflow.engine.runner import create_run_record, mark_run_failed

logger = logging.getLogger(__name__)


def resolve_cron_timezone(timezone_name: str | None) -> tuple[str, ZoneInfo]:
    """
    校验并解析 Cron 表达式所使用的 IANA 时区名（默认取 settings.CRON_DEFAULT_TIMEZONE）。

    参数:
        timezone_name: 可选时区名（如 "Asia/Shanghai"、"UTC"）

    返回:
        (标准化时区名, ZoneInfo 对象) 元组；非法时区名抛出 400 BusinessError
    """
    tz_name = (timezone_name or "").strip() or settings.CRON_DEFAULT_TIMEZONE
    try:
        return tz_name, ZoneInfo(tz_name)
    except ZoneInfoNotFoundError as exc:
        raise BusinessError(f"不支持的时区配置：{tz_name}", code=400) from exc


def validate_and_compute_next_run(
    cron_expr: str,
    *,
    timezone_name: str | None = None,
    base_time_utc: datetime.datetime | None = None,
) -> tuple[str, str, str]:
    """
    严格校验标准 5 段 Cron 表达式并计算下一次触发的 UTC 时间戳（ISO-8601）。

    参数:
        cron_expr: 标准 5 段 Cron 表达式（分 时 日 月 周，如 "0 9 * * *"）
        timezone_name: 解释该表达式的时区名（默认 Asia/Shanghai）
        base_time_utc: 计算基准 UTC 时间（默认为当前 UTC 时间）

    返回:
        (清洗后的 cron_expr, 标准化 timezone_name, next_run_at 的 UTC ISO 字符串)
    """
    cleaned = (cron_expr or "").strip()
    if len(cleaned.split()) != 5 or not croniter.is_valid(cleaned):
        raise BusinessError(
            "Cron 表达式不合法，请输入标准 5 段格式（分 时 日 月 周，例如：0 9 * * *）",
            code=400,
        )

    tz_name, tz_info = resolve_cron_timezone(timezone_name)
    now_utc = base_time_utc or datetime.datetime.now(datetime.UTC)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=datetime.UTC)

    # 先转换到目标时区再交给 croniter 计算，确保 "0 9 * * *" 是目标时区的 09:00 而非 UTC 09:00
    local_base = now_utc.astimezone(tz_info)
    next_local: datetime.datetime = croniter(cleaned, local_base).get_next(
        datetime.datetime
    )
    next_utc = next_local.astimezone(datetime.UTC)
    return cleaned, tz_name, next_utc.isoformat()


def _parse_iso_utc(raw: str | None) -> datetime.datetime | None:
    """将配置中的 ISO-8601 时间字符串解析为带 UTC 时区的 datetime，解析失败返回 None。"""
    if not raw or not isinstance(raw, str):
        return None
    try:
        dt = datetime.datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=datetime.UTC)
        return dt.astimezone(datetime.UTC)
    except ValueError:
        return None


class WorkflowCronScheduler:
    """
    后台轻量 Cron 调度器：按固定间隔扫描已启用的 Cron 触发器并将到期任务投递至 RabbitMQ。
    """

    def __init__(self, poll_interval: float | None = None) -> None:
        self._poll_interval = poll_interval or settings.CRON_POLL_INTERVAL_SECONDS
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        """在 FastAPI lifespan 启动后台 Cron 扫描协程（幂等调用）。"""
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop())
            logger.info(
                "Cron 定时调度器已启动 poll_interval=%.1fs default_tz=%s",
                self._poll_interval,
                settings.CRON_DEFAULT_TIMEZONE,
            )

    async def stop(self) -> None:
        """在 FastAPI lifespan 优雅停止后台 Cron 扫描协程。"""
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None

    async def _loop(self) -> None:
        """调度器常驻循环：单轮异常捕获兜底，确保不会因瞬时 DB/MQ 抖动退出调度。"""
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Cron 调度器单轮扫描发生异常")
            await asyncio.sleep(self._poll_interval)

    async def tick(self, now_utc: datetime.datetime | None = None) -> int:
        """
        执行单轮到期扫描与投递逻辑（拆分为独立方法便于单元测试直接驱动，无需等待 sleep）。

        参数:
            now_utc: 可选当前 UTC 时间（测试注入用，生产默认取 datetime.now(UTC)）

        返回:
            本轮成功投递到 RabbitMQ 的定时任务数量
        """
        current_utc = now_utc or datetime.datetime.now(datetime.UTC)
        if current_utc.tzinfo is None:
            current_utc = current_utc.replace(tzinfo=datetime.UTC)

        # 1. 短事务读取所有已启用的 Cron 触发器
        async with AsyncSessionLocal() as db:
            triggers = (
                (
                    await db.execute(
                        select(WorkflowTrigger).where(
                            WorkflowTrigger.trigger_type == "cron",
                            WorkflowTrigger.enabled.is_(True),
                        )
                    )
                )
                .scalars()
                .all()
            )

            dispatched = 0
            config_changed = False

            for trigger in triggers:
                cfg = dict(trigger.config or {})
                cron_expr = cfg.get("cron")
                if not isinstance(cron_expr, str) or not cron_expr.strip():
                    continue

                tz_name = cfg.get("timezone")
                next_run_dt = _parse_iso_utc(cfg.get("next_run_at"))

                # 历史数据尚未初始化 next_run_at：自动补算下一次触发时间并落库，不立刻补跑
                if next_run_dt is None:
                    try:
                        cleaned_expr, resolved_tz, next_iso = (
                            validate_and_compute_next_run(
                                cron_expr,
                                timezone_name=tz_name,
                                base_time_utc=current_utc,
                            )
                        )
                    except BusinessError:
                        logger.warning(
                            "跳过无效 Cron 表达式 trigger_id=%s cron=%s",
                            trigger.id,
                            cron_expr,
                        )
                        continue
                    cfg["cron"] = cleaned_expr
                    cfg["timezone"] = resolved_tz
                    cfg["next_run_at"] = next_iso
                    # 注意：SQLAlchemy JSONB 必须赋新字典对象才会触发脏检测并 UPDATE
                    trigger.config = cfg
                    config_changed = True
                    continue

                # 尚未到点，跳过
                if next_run_dt > current_utc:
                    continue

                # 2. 到点触发：先抢占 Redis 分钟级分布式防重锁，防多实例重复投递
                fire_slot = next_run_dt.strftime("%Y-%m-%dT%H:%M")
                locked = await cache.acquire_cron_fire_lock(
                    str(trigger.id), fire_slot
                )

                # 无论是否抢到锁，都把 next_run_at 推进到基于 current_utc 的下一个未来周期，
                # 防止服务停机后重启疯狂补跑历史积压的几十次定时任务
                try:
                    cleaned_expr, resolved_tz, next_iso = validate_and_compute_next_run(
                        cron_expr,
                        timezone_name=tz_name,
                        base_time_utc=current_utc,
                    )
                except BusinessError:
                    continue

                cfg["cron"] = cleaned_expr
                cfg["timezone"] = resolved_tz
                cfg["next_run_at"] = next_iso
                if locked:
                    cfg["last_triggered_at"] = current_utc.isoformat()
                trigger.config = cfg
                config_changed = True

                if not locked:
                    continue

                # 3. 校验目标工作流存在且未归档，确定发布快照或草稿模式
                wf = (
                    await db.execute(
                        select(Workflow).where(
                            Workflow.id == trigger.workflow_id,
                            Workflow.workspace_id == trigger.workspace_id,
                            Workflow.status != "archived",
                        )
                    )
                ).scalar_one_or_none()
                if wf is None:
                    logger.warning(
                        "Cron 关联工作流不存在或已归档，跳过触发 trigger_id=%s workflow_id=%s",
                        trigger.id,
                        trigger.workflow_id,
                    )
                    continue

                version_id = wf.published_version_id
                run_mode = "published" if version_id is not None else "debug"
                raw_inputs = cfg.get("inputs")
                inputs = raw_inputs if isinstance(raw_inputs, dict) else {}

                # 4. 写 queued 运行记录并投递 RabbitMQ（投递失败补偿标记 failed，不中断其他 Cron）
                run_id = generate_uuid7()
                try:
                    await create_run_record(
                        run_id=run_id,
                        workspace_id=trigger.workspace_id,
                        workflow_id=trigger.workflow_id,
                        version_id=version_id,
                        inputs=inputs,
                        trigger_type="cron",
                        end_user_id=f"cron:{trigger.id}",
                        status="queued",
                    )
                    job = WorkflowAsyncJob(
                        run_id=str(run_id),
                        workspace_id=str(trigger.workspace_id),
                        workflow_id=str(trigger.workflow_id),
                        version_id=str(version_id) if version_id else None,
                        mode=run_mode,
                        inputs=inputs,
                    )
                    await workflow_rabbitmq.publish(job)
                    dispatched += 1
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        "Cron 任务投递 RabbitMQ 失败 trigger_id=%s run_id=%s err=%s",
                        trigger.id,
                        run_id,
                        exc,
                    )
                    await mark_run_failed(
                        run_id, f"Cron 定时任务投递 RabbitMQ 失败: {exc}"
                    )

            if config_changed:
                await db.commit()

            return dispatched


# 全局 Cron 调度器单例（在 main.py lifespan 随应用启停）
cron_scheduler = WorkflowCronScheduler()
