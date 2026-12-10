from fastapi import Request
from fastapi.responses import JSONResponse


class BusinessError(Exception):
    def __init__(self, message: str, code: int = 400):
        self.message = message
        self.code = code


def ok(data=None, message="ok"):
    return {"code": 0, "message": message, "data": data}


async def business_error_handler(_: Request, exc: "BusinessError") -> JSONResponse:
    return JSONResponse(
        content={"code": exc.code, "message": exc.message, "data": None},
    )
