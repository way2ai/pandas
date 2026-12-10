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
