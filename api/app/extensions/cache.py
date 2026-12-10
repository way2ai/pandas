"""
缓存封装

单进程内存 dict 只适合本地联调；
TODO:多副本部署或重启后验证码会丢，生产请换 Redis（带 TTL）。
"""

import secrets
import time

from app.configs import settings

# 内存缓存，用于存储邮箱验证码及其过期时间，
# 格式为 {email: (code, expire_at)}
_codes: dict[str, tuple[str, float]] = {}


def generate_and_store_code(email: str) -> str:
    """
    生成验证码并存储在内存中，带过期时间。
    参数：
        email: 邮箱地址
    返回：
        生成的验证码字符串
    """
    # code = f"{secrets.randbelow(1_000_000):06d}"
    code = "123"
    # 设置验证码及过期时间
    _codes[email] = (code, time.time() + settings.VERIFY_CODE_TTL_SECONDS)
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
    # 从内存缓存中获取验证码记录
    # 使用一次后删除（原子操作，避免Check-Then-Act竞态条件）
    record = _codes.pop(email, None)
    if not record:
        return False

    # 如果验证码记录存在，解包出验证码和过期时间
    expected_code, expire_at = record
    if time.time() > expire_at:
        # 验证码已过期
        return False
    # 验证码未过期，进行比对
    return secrets.compare_digest(expected_code, code)
