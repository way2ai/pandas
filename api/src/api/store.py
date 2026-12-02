import secrets
import time

from . import config

"""
单进程内存 dict 只适合本地联调；多副本部署或重启后验证码会丢，生产请换 Redis（带 TTL）。
"""
_codes: dict[str, tuple[str, float]] = {}


def generate_and_store_code(email: str) -> str:
    """
    生成验证码并存储在内存中，带过期时间。
    参数：
        email: 邮箱地址
    返回：
        生成的验证码字符串
    """
    code = f"{secrets.randbelow(1_000_000):06d}"
    _codes[email] = (code, time.time() + config.VERIFY_CODE_TTL_SECONDS)
    return code


def verify_code(email: str, code: str) -> bool:
    """
    验证邮箱对应的验证码是否正确且未过期，正确则一次性使用。
    参数：
        email: 邮箱地址
        code: 用户输入的验证码
    返回：
        True 表示验证码正确且未过期，False 表示验证码错误或已过期。
    """
    record = _codes.get(email)
    if not record:
        return False
    expected_code, expire_at = record
    if time.time() > expire_at:
        _codes.pop(email, None)
        return False
    ok = secrets.compare_digest(expected_code, code)
    if ok:
        _codes.pop(email, None)  # 一次性使用
    return ok
