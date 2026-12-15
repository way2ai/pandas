import secrets  # 安全随机数与防时序攻击比对工具

import redis.asyncio as redis  # 导入 redis 官方自带的异步子模块

from app.configs import settings

# 创建全局异步 Redis 客户端（内部自带异步连接池，不要每次请求都重新创建！）
redis_client = redis.from_url(
    settings.REDIS_URL,
    decode_responses=True,  # 重要！自动把 Redis 返回的字节 b"123" 解码成字符串 "123"
)

# 统一给 Redis Key 加业务前缀，防止不同模块的 Key 命名冲突（Redis 最佳实践）
VERIFY_CODE_PREFIX = "auth:verify_code:"


async def generate_and_store_code(email: str) -> str:
    code = "123"  # 开发期固定方便调试，生产可改回 secrets 6 位随机数
    key = f"{VERIFY_CODE_PREFIX}{email}"
    # await 等待异步网络 I/O；ex 参数设置秒级过期时间（TTL），到期 Redis 自动删除
    await redis_client.set(key, code, ex=settings.VERIFY_CODE_TTL_SECONDS)
    return code


async def verify_code(email: str, code: str) -> bool:
    key = f"{VERIFY_CODE_PREFIX}{email}"
    # getdel（Redis 6.2+）：原子性地“读取并删除”该 Key，防止两个并发请求同时读到同一个验证码
    expected_code = await redis_client.getdel(key)
    if not expected_code:
        return False
    # compare_digest 常量时间比对，防止时序侧信道攻击
    return secrets.compare_digest(expected_code, code)


async def close_redis() -> None:
    # 应用关闭时优雅释放 Redis 连接池（在 main.py 的 lifespan 里调用）
    await redis_client.aclose()
