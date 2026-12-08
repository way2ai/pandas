from fastapi import APIRouter

from api.response import ok

router = APIRouter(prefix="/agent", tags=["agent"])


"""
TODO：Agent
1. 流式（SSE） & 非流式接口
2. 兼容多种聊天模型格式（OpenAI、Authoripic）
3. API Key 放环境变量
4. 工具调用
5. 会话存储（先放内存、再考虑持久化）
"""


@router.get("/list")
def list():
    list = []
    for i in range(100):
        list.append({"id": i, "name": f"Agent {i}"})
    return ok({"list": list})


@router.post("/chat")
def chat():
    return ok(None)
