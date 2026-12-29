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


async def close_redis() -> None:
    """
    关闭全局异步 Redis 客户端并释放底层连接池（在应用关闭时调用）。

    返回:
        None
    """
    # 应用关闭时优雅释放 Redis 连接池（在 main.py 的 lifespan 里调用）
    await redis_client.aclose()
