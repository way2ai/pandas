from fastapi import APIRouter

router = APIRouter(prefix="/agent", tags=["agent"])


"""
TODO：Agent
1. 流式（SSE） & 非流式接口
2. 兼容多种聊天模型格式（OpenAI、Authoripic）
3. API Key 放环境变量
4. 工具调用
5. 会话存储（先放内存、再考虑持久化）
"""


@router.post("/chat")
def chat():
    return None
