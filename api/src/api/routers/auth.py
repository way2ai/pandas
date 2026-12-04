from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import security, store
from ..database import get_db
from ..deps import get_current_user
from ..models import User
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


@router.post("/signin")
def signin(body: LoginRequest, db: Annotated[Session, Depends(get_db)]):
    if not store.verify_code(body.email, body.verifyCode):
        raise BusinessError("验证码错误或已过期")
    try:
        password = security.decrypt_password(body.password)
    except Exception as exc:
        raise BusinessError("密码解密失败，请重新登录") from exc

    stmt = select(User).where(User.email == body.email)
    result = db.execute(stmt)
    existing_user = result.scalar_one_or_none()
    if not existing_user:
        raise BusinessError("用户不存在/密码错误")

    if not security.verify_password(password, existing_user.password_hash):
        raise BusinessError("用户不存在/密码错误")

    if not existing_user.is_active:
        raise BusinessError("用户已被禁用")

    token = security.create_access_token(subject=str(existing_user.id))
    user = UserInfo(
        id=str(existing_user.id), email=existing_user.email, name=existing_user.name
    )
    return ok(LoginResult(token=token, user=user).model_dump())


@router.post("/signup")
def signup(body: LoginRequest, db: Annotated[Session, Depends(get_db)]):
    stmt = select(User).where(User.email == body.email)
    result = db.execute(stmt)
    existing_user = result.scalar_one_or_none()
    if existing_user:
        raise BusinessError("用户已存在")

    try:
        password = security.decrypt_password(body.password)
    except Exception as exc:
        raise BusinessError("密码解密失败，请重新登录") from exc

    password_hash = security.hash_password(password)
    new_user = User(
        email=body.email,
        name=body.email.split("@")[0],
        password_hash=password_hash,
        is_active=True,
    )
    db.add(new_user)
    db.commit()
    db.refresh(new_user)

    token = security.create_access_token(subject=str(new_user.id))
    user = UserInfo(id=str(new_user.id), email=new_user.email, name=new_user.name)
    return ok(LoginResult(token=token, user=user).model_dump())


@router.get("/me")
def me(current_user: Annotated[User, Depends(get_current_user)]):

    user = UserInfo(
        id=str(current_user.id), email=current_user.email, name=current_user.name
    )
    return ok(user.model_dump())
