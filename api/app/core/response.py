"""
通用响应封装

用于统一处理业务错误和成功响应

BusinessError：用于表示业务错误的异常类
ok()：用于返回成功响应的函数，返回格式为 {"code": 0, "message": message, "data": data}
"""

from fastapi import Request
from fastapi.responses import JSONResponse


class BusinessError(Exception):
    def __init__(self, message: str, code: int = 400):
        self.message = message
        self.code = code


def ok(data=None, message="ok"):
    return {"code": 0, "message": message, "data": data}


async def business_error_handler(_: Request, exc: "BusinessError") -> JSONResponse:
    """
    业务错误处理函数

    async: FastAPI 推荐使用的异常处理签名
    _: 表示请求对象，但在该函数中未使用
    exc: 表示捕获到的 BusinessError 异常实例
    返回值: 返回一个 JSONResponse 对象，包含错误码、错误信息和空数据
    """
    # 返回业务错误的 JSON 响应
    return JSONResponse(
        content={"code": exc.code, "message": exc.message, "data": None},
    )
