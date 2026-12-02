from fastapi import APIRouter

from .. import security, store
from ..response import BusinessError, ok
from ..schemas import (
    GetCodeRequest,
    LoginRequest,
    LoginResult,
    PublicKeyResult,
    UserInfo,
)

router = APIRouter(prefix="/auth", tags=["auth"])


@router.get("/publicKey")
def get_public_key():
    return ok(PublicKeyResult(publicKey=security.get_public_key_pem()))


@router.post("/getCode")
def get_code(body: GetCodeRequest):
    code = store.generate_and_store_code(body.email)
    print(f"[dev] verify code for {body.email}: {code}")  # TODO: 换成真实发邮件
    return ok(message="验证码已发送")


@router.post("/login")
def login(body: LoginRequest):
    if not store.verify_code(body.email, body.verifyCode):
        raise BusinessError("验证码错误或已过期")
    try:
        password = security.decrypt_password(body.password)
    except Exception as exc:
        raise BusinessError("密码解密失败，请重新登录") from exc

    # TODO: 换成真实用户库查询 + 密码哈希比对
    if not password:
        raise BusinessError("邮箱或密码错误")

    token = security.create_access_token(subject=body.email)
    user = UserInfo(id=body.email, name=body.email.split("@")[0])
    return ok(LoginResult(token=token, user=user).model_dump())
