import uuid
from typing import Annotated

from fastapi import Depends, Header
from sqlalchemy.orm import Session

from .database import get_db
from .models import User
from .response import BusinessError
from .src.api import security


def get_current_user(
    db: Annotated[Session, Depends(get_db)],
    authorization: Annotated[str | None, Header(alias="X-Way2AI-Authorization")] = None,
) -> User:
    """
    Get the current user from the authorization header.
    Raises BusinessError if the header is missing or invalid.
    """
    if authorization is None:
        raise BusinessError("X-Way2AI-Authorization header missing", code=401)

    if not authorization.startswith("Bearer "):
        raise BusinessError("Invalid token format: Bearer xxx", code=401)
    token = authorization.split(" ")[1]
    if not token:
        raise BusinessError("Invalid token format", code=401)

    try:
        payload = security.decode_access_token(token)
        sub = payload["sub"]
        user_id = uuid.UUID(sub)
    except (ValueError, KeyError) as exc:
        raise BusinessError("Invalid token", code=401) from exc
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise BusinessError("User not found or inactive", code=401)
    return user
