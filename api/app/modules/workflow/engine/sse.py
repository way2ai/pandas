import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Any


def format_sse(event: str, data: dict[str, Any]) -> str:
    """
    将事件名与数据字典格式化为标准 W3C SSE 帧字符串。

    参数:
        event: 事件类型名（如 "node_started"、"llm_chunk"、"ping"）
        data: 可 JSON 序列化的事件载荷字典

    返回:
        形如 'event: node_started\\ndata: {...}\\n\\n' 的字符串（末尾双换行标志一帧结束）
    """
    # ensure_ascii=False 保留中文；default=str 兜底把 UUID/datetime 自动转字符串不报错
    payload = json.dumps(data, ensure_ascii=False, default=str)
    return f"event: {event}\ndata: {payload}\n\n"


class SSEStream:
    """基于 asyncio.Queue 的多生产者、单消费者串行 SSE 推送器"""

    def __init__(self, ping_interval: float = 15.0) -> None:
        # 队列元素为 (事件名, 数据字典) 元组，或 None（哨兵值，表示流结束）
        self._queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()
        self._ping_interval = ping_interval
        self._closed = False

    async def emit(self, event: str, data: dict[str, Any]) -> None:
        """
        向队列追加一条 SSE 事件（可安全作为 compiler.py 的 on_event 回调传入）。

        参数:
            event: 事件名
            data: 事件载荷字典
        """
        if not self._closed:
            await self._queue.put((event, data))

    async def close(self) -> None:
        """关闭流：向队列放入 None 哨兵值，通知消费者退出循环"""
        if not self._closed:
            self._closed = True
            await self._queue.put(None)

    async def stream(self) -> AsyncIterator[str]:
        """
        单消费者异步生成器：顺序取出事件并 yield 为 SSE 文本帧，供 FastAPI StreamingResponse 消费。

        返回:
            AsyncIterator[str]: 每次 yield 一帧完整的 SSE 字符串
        """
        while True:
            try:
                item = await asyncio.wait_for(
                    self._queue.get(), timeout=self._ping_interval
                )
                if item is None:
                    break

                event, data = item
                yield format_sse(event, data)
            except TimeoutError:
                yield format_sse("ping", {"ts": int(time.time())})
                continue
