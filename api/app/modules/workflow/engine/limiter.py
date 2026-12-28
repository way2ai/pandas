import asyncio
import time

from app.extensions.cache import redis_client

# 业务常量（对照 workflow.md）
MAX_CONCURRENT_RUNS_PER_WORKFLOW = 3  # 同一工作流最多同时运行 3 个实例
MAX_CONCURRENT_NODES_PER_RUN = 5  # 单次运行最多同时执行 5 个并行节点
DEFAULT_LEASE_TTL_SECONDS = 300  # 单次运行的 Redis 并发租约 5 分钟（防进程崩溃死锁）

# Redis Lua 原子脚本：清理过期僵尸租约 -> 检查当前并发数 -> 占位
# KEYS[1] = 限流 Key，ARGV[1] = 当前时间戳，ARGV[2] = 过期时间戳，ARGV[3] = 最大并发数，ARGV[4] = run_id，ARGV[5] = Key 兜底 TTL
_ACQUIRE_LUA = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local expire_at = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local run_id = ARGV[4]
local key_ttl = tonumber(ARGV[5])

-- 1. 清除所有已过期的僵尸租约（进程异常退出遗留）
redis.call('ZREMRANGEBYSCORE', key, '-inf', now)

-- 2. 检查当前活跃并发数是否已达上限
local current = redis.call('ZCARD', key)
if current >= limit then
    return 0
end

-- 3. 写入当前 run_id 的租约，并给整个 Key 续一个兜底过期时间防内存残留
redis.call('ZADD', key, expire_at, run_id)
redis.call('EXPIRE', key, key_ttl)
return 1
"""


class WorkflowConcurrencyLimiter:
    """基于 Redis ZSET + Lua 的分布式工作流并发限流器（带 TTL 租约防死锁）"""

    def __init__(
        self,
        max_concurrent: int = MAX_CONCURRENT_RUNS_PER_WORKFLOW,
        lease_ttl: int = DEFAULT_LEASE_TTL_SECONDS,
    ) -> None:
        self._max_concurrent = max_concurrent
        self._lease_ttl = lease_ttl
        # register_script 会自动用 EVALSHA 缓存脚本哈希，减少网络传输开销
        self._acquire_script = redis_client.register_script(_ACQUIRE_LUA)

    @staticmethod
    def _key(workspace_id: str, workflow_id: str) -> str:
        return f"wf:conc:{workspace_id}:{workflow_id}"

    async def acquire(self, workspace_id: str, workflow_id: str, run_id: str) -> bool:
        """
        尝试为本次运行申请 1 个并发槽位（原子操作）。

        返回:
            True 表示申请成功；False 表示已达并发上限（应返回 429）
        """
        now = time.time()
        expire_at = now + self._lease_ttl
        result = await self._acquire_script(
            keys=[self._key(workspace_id, workflow_id)],
            args=[now, expire_at, self._max_concurrent, run_id, self._lease_ttl + 60],
        )
        return int(result) == 1

    async def release(self, workspace_id: str, workflow_id: str, run_id: str) -> None:
        """
        释放指定 run_id 占用的并发槽位（幂等操作；运行结束或进入人工审批挂起时调用）。
        """
        # ZREM 只删除指定成员 run_id：即使重复调用也不会影响其他正在运行的任务
        await redis_client.zrem(self._key(workspace_id, workflow_id), run_id)

    async def active_count(self, workspace_id: str, workflow_id: str) -> int:
        """
        查询当前工作流正在占用的有效并发数（先清过期项，再 ZCARD 计数）。
        """
        key = self._key(workspace_id, workflow_id)
        await redis_client.zremrangebyscore(key, "-inf", time.time())
        return int(await redis_client.zcard(key))


def create_node_semaphore(
    limit: int = MAX_CONCURRENT_NODES_PER_RUN,
) -> asyncio.Semaphore:
    """
    为单次工作流运行创建一个协程级信号量，限制并行分支最多同时跑 5 个节点，多余节点自动排队。
    """
    return asyncio.Semaphore(limit)


# 全局默认工作流并发限流器实例
workflow_limiter = WorkflowConcurrencyLimiter()
