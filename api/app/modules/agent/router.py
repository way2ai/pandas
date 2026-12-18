"""
Agent 业务模块路由封装
"""

from fastapi import APIRouter

from app.core.response import ok

router = APIRouter(prefix="/agent", tags=["agent"])


"""
Agent 业务路由

TODO：Agent
1. 流式（SSE） & 非流式接口
2. 兼容多种聊天模型格式（OpenAI、Authoripic）
3. API Key 放环境变量
4. 工具调用
5. 会话存储（先放内存、再考虑持久化）
"""


@router.get("/list")
def list():
    """
    获取 Agent 列表接口（当前返回模拟数据）。

    返回:
        统一成功响应字典，data 中包含 Agent 列表
    """
    list = []
    for i in range(100):
        list.append({"id": i, "name": f"Agent {i}"})
    return ok({"list": list})


@router.post("/chat")
def chat():
    """
    Agent 对话接口（占位接口，待实现流式/非流式聊天逻辑）。

    返回:
        统一成功响应字典，data 为 None
    """
    return ok(None)
