import json
import secrets  # 安全随机数与防时序攻击比对工具
from typing import Any

import redis.asyncio as redis  # 导入 redis 官方自带的异步子模块

from app.configs import settings

# 创建全局异步 Redis 客户端（内部自带异步连接池，不要每次请求都重新创建！）
redis_client = redis.from_url(
    settings.REDIS_URL,
    decode_responses=True,  # 重要！自动把 Redis 返回的字节 b"123" 解码成字符串 "123"
)

# 统一给 Redis Key 加业务前缀，防止不同模块的 Key 命名冲突（Redis 最佳实践）
VERIFY_CODE_PREFIX = "auth:verify_code:"
WORKSPACE_MEMBER_PREFIX = "ws:member:"
WORKSPACE_MEMBER_TTL_SECONDS = 300  # 空间成员角色缓存 5 分钟，变更时主动删除保证秒级生效
WORKFLOW_CONV_PREFIX = "wf:conv:"
WORKFLOW_CONV_TTL_SECONDS = 7 * 24 * 3600  # 会话变量默认保留 7 天（会话期间生效）
FILE_UPLOAD_RATE_PREFIX = "wf:upload_rate:"
WORKFLOW_IDEMPOTENCY_PREFIX = "wf:idempotency:"
WORKFLOW_CRON_FIRE_PREFIX = "wf:cron:fire:"

# Lua 原子比对删除脚本（Compare-And-Delete）：
# 只有当 Redis 当前值等于本次请求写入的 run_id 时才删除，防止误删其他并发请求新写入的幂等键
_RELEASE_IDEMPOTENCY_LUA = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("del", KEYS[1])
end
return 0
"""


async def generate_and_store_code(email: str) -> str:
    """
    为指定邮箱生成验证码并存入 Redis，同时设置过期时间（TTL）。

    参数:
        email: 接收验证码的用户邮箱

    返回:
        生成的验证码字符串
    """
    code = "123"  # 开发期固定方便调试，生产可改回 secrets 6 位随机数
    key = f"{VERIFY_CODE_PREFIX}{email}"
    # await 等待异步网络 I/O；ex 参数设置秒级过期时间（TTL），到期 Redis 自动删除
    await redis_client.set(key, code, ex=settings.VERIFY_CODE_TTL_SECONDS)
    return code


async def verify_code(email: str, code: str) -> bool:
    """
    校验邮箱验证码是否正确，验证时原子读取并删除 Redis 中的记录（一次性有效）。

    参数:
        email: 待校验的用户邮箱
        code: 用户提交的验证码字符串

    返回:
        验证码存在且匹配时返回 True，否则返回 False
    """
    key = f"{VERIFY_CODE_PREFIX}{email}"
    # getdel（Redis 6.2+）：原子性地“读取并删除”该 Key，防止两个并发请求同时读到同一个验证码
    expected_code = await redis_client.getdel(key)
    if not expected_code:
        return False
    # compare_digest 常量时间比对，防止时序侧信道攻击
    return secrets.compare_digest(expected_code, code)


async def get_workspace_member_role(workspace_id: str, user_id: str) -> str | None:
    """
    从 Redis 读取用户在指定工作空间的缓存角色。

    参数:
        workspace_id: 工作空间 UUID 字符串
        user_id: 用户 UUID 字符串

    返回:
        缓存命中返回角色字符串（owner / admin / member），未命中或 Redis 异常返回 None（降级查库）
    """
    key = f"{WORKSPACE_MEMBER_PREFIX}{workspace_id}:{user_id}"
    try:
        return await redis_client.get(key)
    except redis.RedisError:
        return None


async def set_workspace_member_role(
    workspace_id: str, user_id: str, role: str
) -> None:
    """
    将用户在指定工作空间的角色写入 Redis 缓存。

    参数:
        workspace_id: 工作空间 UUID 字符串
        user_id: 用户 UUID 字符串
        role: 空间内角色（owner / admin / member）

    返回:
        None
    """
    key = f"{WORKSPACE_MEMBER_PREFIX}{workspace_id}:{user_id}"
    try:
        await redis_client.set(key, role, ex=WORKSPACE_MEMBER_TTL_SECONDS)
    except redis.RedisError:
        pass


async def invalidate_workspace_member_role(workspace_id: str, user_id: str) -> None:
    """
    主动删除指定用户在某空间的缓存角色（成员被移出或角色变更时调用，保证权限秒级生效）。

    参数:
        workspace_id: 工作空间 UUID 字符串
        user_id: 用户 UUID 字符串

    返回:
        None
    """
    key = f"{WORKSPACE_MEMBER_PREFIX}{workspace_id}:{user_id}"
    try:
        await redis_client.delete(key)
    except redis.RedisError:
        pass


async def get_workflow_conversation_vars(
    workspace_id: str, workflow_id: str, conversation_id: str
) -> dict[str, Any]:
    """
    从 Redis 读取指定工作流在当前 conversation_id 下已持久化的会话变量。

    参数:
        workspace_id: 工作空间 UUID 字符串
        workflow_id: 工作流 UUID 字符串
        conversation_id: 对话 ID

    返回:
        会话变量字典；未命中或 Redis 异常时返回空字典
    """
    key = f"{WORKFLOW_CONV_PREFIX}{workspace_id}:{workflow_id}:{conversation_id}"
    try:
        raw = await redis_client.get(key)
        if not raw:
            return {}
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except (redis.RedisError, ValueError):
        return {}


async def set_workflow_conversation_vars(
    workspace_id: str,
    workflow_id: str,
    conversation_id: str,
    variables: dict[str, Any],
) -> None:
    """
    将合并后的会话变量写入 Redis（按 conversation_id 隔离，带 TTL 自动过期），
    保证同一对话后续轮次自动继承这些变量。

    参数:
        workspace_id: 工作空间 UUID 字符串
        workflow_id: 工作流 UUID 字符串
        conversation_id: 对话 ID
        variables: 待持久化的会话变量字典
    """
    key = f"{WORKFLOW_CONV_PREFIX}{workspace_id}:{workflow_id}:{conversation_id}"
    try:
        await redis_client.set(
            key,
            json.dumps(variables, ensure_ascii=False),
            ex=WORKFLOW_CONV_TTL_SECONDS,
        )
    except (redis.RedisError, TypeError):
        pass


async def check_file_upload_rate_limit(
    workspace_id: str,
    user_id: str,
    limit: int = 10,
    window_seconds: int = 60,
) -> bool:
    """
    基于 Redis 固定窗口计数器的文件上传限流器（防止恶意高频刷上传打满 MinIO/带宽）。

    参数:
        workspace_id: 工作空间 UUID 字符串
        user_id: 上传者标识
        limit: 窗口期内允许的最大上传次数（默认 10 次/分钟）
        window_seconds: 限流窗口时长（秒）

    返回:
        未超限返回 True，超限返回 False（Redis 异常时降级放行）
    """
    key = f"{FILE_UPLOAD_RATE_PREFIX}{workspace_id}:{user_id}"
    try:
        count = await redis_client.incr(key)
        if count == 1:
            await redis_client.expire(key, window_seconds)
        return count <= limit
    except redis.RedisError:
        return True


async def acquire_workflow_idempotency_key(
    workspace_id: str,
    workflow_id: str,
    idempotency_key: str,
    run_id: str,
    ttl_seconds: int | None = None,
) -> tuple[bool, str]:
    """
    原子抢占工作流运行幂等键（基于 Redis `SET key value NX EX ttl`）。

    设计思想：
    - 使用 Redis 单命令 `SET ... NX EX`（时间复杂度 O(1)），将“判重 + 写入 + 设过期时间”
      合并为单次原子操作，彻底消除先 GET 再 SET 导致的并发竞态（TOCTOU）重复执行问题；
    - 按 `(workspace_id, workflow_id, idempotency_key)` 三元组隔离，避免跨租户或跨工作流冲突。

    参数:
        workspace_id: 工作空间 UUID 字符串
        workflow_id: 工作流 UUID 字符串
        idempotency_key: 调用方传入的幂等键（如订单号、请求 UUID）
        run_id: 本次新生成的运行实例 UUID 字符串
        ttl_seconds: 幂等键保留时长（秒），默认取 settings.WORKFLOW_IDEMPOTENCY_TTL_SECONDS

    返回:
        tuple[bool, str]:
        - `(True, run_id)`：首次请求抢占成功，可继续执行工作流；
        - `(False, existing_run_id)`：命中重复请求，返回之前已关联的 run_id 供复查/复用。
    """
    ttl = ttl_seconds or settings.WORKFLOW_IDEMPOTENCY_TTL_SECONDS
    key = f"{WORKFLOW_IDEMPOTENCY_PREFIX}{workspace_id}:{workflow_id}:{idempotency_key}"
    try:
        # nx=True 对应 Redis NX（仅 Key 不存在时写入），ex=ttl 设置秒级过期防 Key 永久堆积
        created = await redis_client.set(key, run_id, nx=True, ex=ttl)
        if created:
            return True, run_id

        # 未抢占到说明该幂等键已存在，读取已绑定的 run_id 返回给调用层做幂等响应
        existing_run_id = await redis_client.get(key)
        if existing_run_id:
            return False, existing_run_id

        # 极端边界：恰好在 SET NX 与 GET 之间的微秒过期，再原子尝试写入一次
        retry_created = await redis_client.set(key, run_id, nx=True, ex=ttl)
        if retry_created:
            return True, run_id
        existing_run_id = await redis_client.get(key)
        return (False, existing_run_id) if existing_run_id else (True, run_id)
    except redis.RedisError:
        # Redis 异常时降级放行，避免阻塞主业务
        return True, run_id


async def release_workflow_idempotency_key(
    workspace_id: str,
    workflow_id: str,
    idempotency_key: str,
    expected_run_id: str,
) -> None:
    """
    回滚释放幂等键（仅当建库或入队失败时调用，允许客户端使用同一幂等键安全重试）。

    使用 Lua 脚本保证比对与删除的原子性，不会误删其他请求写入的幂等记录。

    参数:
        workspace_id: 工作空间 UUID 字符串
        workflow_id: 工作流 UUID 字符串
        idempotency_key: 调用方传入的幂等键
        expected_run_id: 本次请求抢占时写入的 run_id
    """
    key = f"{WORKFLOW_IDEMPOTENCY_PREFIX}{workspace_id}:{workflow_id}:{idempotency_key}"
    try:
        # eval(script, numkeys, key1, arg1)：Redis 单线程执行 Lua，天然原子
        await redis_client.eval(_RELEASE_IDEMPOTENCY_LUA, 1, key, expected_run_id)
    except redis.RedisError:
        pass


async def acquire_cron_fire_lock(
    trigger_id: str,
    fire_slot: str,
    ttl_seconds: int = 120,
) -> bool:
    """
    抢占 Cron 触发器的分钟级分布式防重锁（基于 Redis `SET key 1 NX EX`）。

    设计思想：
    - 多实例部署时，多个 FastAPI 进程的后台调度器可能在同一时刻扫到同一个到期 Cron；
    - 以 `trigger_id + 触发分钟槽（如 2026-12-29T09:00）` 作为 Key 执行原子 `SET NX EX`，
      只有抢到锁的那个实例会写库并投递 RabbitMQ，其余实例直接跳过，保证精确触发一次（Exactly-Once）。

    参数:
        trigger_id: WorkflowTrigger 的 UUID 字符串
        fire_slot: 触发时间槽标识（建议精确到分钟，如 "2026-12-29T01:00"）
        ttl_seconds: 锁过期时间（秒），默认 120s 覆盖整个触发分钟窗口

    返回:
        True 表示当前实例抢占成功应当触发；False 表示已被其他实例触发过应当跳过
    """
    key = f"{WORKFLOW_CRON_FIRE_PREFIX}{trigger_id}:{fire_slot}"
    try:
        acquired = await redis_client.set(key, "1", nx=True, ex=ttl_seconds)
        return bool(acquired)
    except redis.RedisError:
        # Redis 异常时单机开发场景放行，并交由 DB 状态推进兜底
        return True


async def close_redis() -> None:
    """
    关闭全局异步 Redis 客户端并释放底层连接池（在应用关闭时调用）。

    返回:
        None
    """
    # 应用关闭时优雅释放 Redis 连接池（在 main.py 的 lifespan 里调用）
    await redis_client.aclose()
