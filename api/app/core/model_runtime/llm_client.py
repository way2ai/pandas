# Callable / Awaitable：用来标注“异步回调函数”的类型
from collections.abc import Awaitable, Callable

# dataclass：Python 标准库装饰器，自动帮数据类生成 __init__、__repr__ 等样板方法
from dataclasses import dataclass, field

from openai import AsyncOpenAI

from app.configs.settings import settings

# 类型别名（Python 3.12 新语法 type ... = ...）：
# 表示接收 (chunk_type, delta) 两个 str 参数的异步回调函数
ChunkCallback = Callable[[str, str], Awaitable[None]]


@dataclass
class LlmResponse:
    """大模型单次调用的汇总结果"""

    reasoning_content: str = ""
    text: str = ""
    # dataclass 里可变默认值同样要用 field(default_factory=...)，不能直接写 = {}
    usage: dict[str, int] = field(
        default_factory=lambda: {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
        }
    )


# 模块级懒加载单例：复用底层的 httpx 异步连接池，避免每次调 LLM 都重新建立 TCP+TLS 握手
_client: AsyncOpenAI | None = None


def _get_client() -> AsyncOpenAI:
    """
    获取全局复用的 AsyncOpenAI 客户端实例（懒加载）。

    返回:
        配置好 api_key 与 base_url 的 AsyncOpenAI 实例
    """
    global _client  # global 声明：告诉 Python 我们要修改模块顶层的 _client 变量，而非新建局部变量
    if _client is None:
        _client = AsyncOpenAI(
            api_key=settings.LLM_API_KEY or "placeholder",
            base_url=settings.LLM_BASE_URL,
        )
    return _client


async def stream_chat(
    *,  # 星号后的所有参数都必须是“关键字参数”（调用时必须写参数名），防止传参顺序搞混！
    user_prompt: str,
    system_prompt: str = "",
    model_name="kimi-k3",
    model_provider="",
    temperature: float = 0.7,
    top_p: float | None = None,
    timeout_sec: int = 60,
    separate_reasoning: bool = True,
    on_chunk: ChunkCallback | None = None,
) -> LlmResponse:
    """
    调用 OpenAI 兼容接口进行异步流式对话，支持思考过程与正文分离及 Token 统计。

    参数:
        user_prompt: 用户提示词（必填）
        system_prompt: 系统提示词（可选，非空时才会放进 messages）
        model_name: 模型名；传 "default" 时自动使用 settings.LLM_DEFAULT_MODEL
        model_provider: 模型提供商
        temperature: 采样温度
        top_p: 核采样参数（为 None 时不传给接口）
        timeout_sec: 单次请求超时时间（秒）
        separate_reasoning: 是否将 reasoning_content 与正文 text 分开输出
        on_chunk: 每收到一个流式片段时的异步回调 (chunk_type, delta) -> None

    返回:
        LlmResponse（包含完整 reasoning_content、text 和 usage 统计）
    """
    # 1. 解析真实模型名
    actual_model = settings.LLM_DEFAULT_MODEL if model_name == "default" else model_name

    # 2. 组装 OpenAI messages 列表
    messages: list[dict[str, str]] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": user_prompt})

    # 3. 组装可选参数（top_p 为 None 时不传，兼容部分不支持传 null 的模型接口）
    kwargs: dict = {
        "model": actual_model,
        "messages": messages,
        "temperature": temperature,
        "stream": True,
        "stream_options": {"include_usage": True},
        "timeout": timeout_sec,
    }
    if top_p is not None:
        kwargs["top_p"] = top_p

    # 4. 发起异步流式请求（**kwargs 字典解包为关键字参数）
    client = _get_client()
    stream = await client.chat.completions.create(**kwargs)

    # 用列表收集流式碎片，最后 "".join() 保证 O(N) 复杂度
    reasoning_parts: list[str] = []
    text_parts: list[str] = []
    usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}

    async for chunk in stream:
        # 1. 提取 Token 用量（通常只在最后一个 chunk 出现）
        if chunk.usage is not None:
            # `or 0` 是 Python 惯用兜底写法：如果左边是 None 或 0，就取右边的 0
            usage["prompt_tokens"] = chunk.usage.prompt_tokens or 0
            usage["completion_tokens"] = chunk.usage.completion_tokens or 0
            usage["total_tokens"] = chunk.usage.total_tokens or 0

        # 2. 防御空 choices（最后一个带 usage 的 chunk 里 choices 往往是空列表 []）
        # Python 中空列表 [] 在 if 里等价于 False，所以 `if not chunk.choices:` 就是判空
        if not chunk.choices:
            continue

        # 取出本次流式增量对象 delta
        delta = chunk.choices[0].delta

        # 3. 提取推理模型的思考过程（DeepSeek-R1 / Qwen 等通过 reasoning_content 返回）
        # getattr(对象, "属性名", 默认值)：安全读取可能不存在的扩展属性，读不到返回 None 不报错
        reasoning_delta = getattr(delta, "reasoning_content", None)
        if reasoning_delta:
            if separate_reasoning:
                # 分离模式：思考过程单独收集，并以 "reasoning" 类型推给前端
                reasoning_parts.append(reasoning_delta)
                if on_chunk is not None:
                    await on_chunk("reasoning", reasoning_delta)
            else:
                # 不分离模式：直接并入正文流
                text_parts.append(reasoning_delta)
                if on_chunk is not None:
                    await on_chunk("text", reasoning_delta)

        # 4. 提取正文增量 delta.content
        if delta.content:
            text_parts.append(delta.content)
            if on_chunk is not None:
                await on_chunk("text", delta.content)

    return LlmResponse(
        reasoning_content="".join(reasoning_parts),
        text="".join(text_parts),
        usage=usage,
    )
