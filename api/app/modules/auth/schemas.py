"""
认证业务模块的 Pydantic 请求/响应校验模型
"""

from pydantic import BaseModel


class GetCodeRequest(BaseModel):
    email: str


class LoginRequest(BaseModel):
    email: str
    password: str
    verifyCode: str


class LoginResult(BaseModel):
    token: str
    user: "UserInfo"


class PublicKeyResult(BaseModel):
    publicKey: str


class UserInfo(BaseModel):
    id: str
    email: str
    name: str
