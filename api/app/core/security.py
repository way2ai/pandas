"""
加密/解密/认证/哈希封装

RSA / JWT / Argon2

RSA：非对称加密算法，用于加密和解密敏感数据，如密码。
    1. 生成一对 RSA 密钥对，包含私钥和公钥。
    2. 公钥用于加密，私钥用于解密。
    3. 私钥应妥善保管，避免泄露。
JWT：用于生成和验证 JSON Web Token，常用于用户认证。
    1. 生成包含主题和过期时间的 JWT 令牌。
    2. 使用密钥对令牌进行签名。
    3. 验证令牌的有效性和过期时间。
    4. 密钥应妥善保管，避免泄露。
Argon2：密码哈希算法（慢哈希算法），用于安全存储密码，抗 GPU 破解能力强。
    1. 使用 Argon2 对明文密码进行哈希，生成安全的哈希值。
    2. 验证明文密码与哈希值是否匹配。
"""

import base64
import datetime

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHash, VerifyMismatchError
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from app.configs import settings


def _generate_key_pair() -> tuple[bytes, bytes]:
    """
    生成一对 2048 位 RSA 密钥对。

    返回:
        二元组 (private_pem, public_pem)，分别为私钥和公钥的 PEM 编码字节串
    """
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    public_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return private_pem, public_pem


def load_or_create_key_pair() -> None:
    """
    加载现有的 RSA 密钥对，如果本地密钥文件不存在则生成新的密钥对并写入磁盘。

    返回:
        None
    """
    settings.KEYS_DIR.mkdir(parents=True, exist_ok=True)
    if not (settings.PRIVATE_KEY_PATH.exists() and settings.PUBLIC_KEY_PATH.exists()):
        private_pem, public_pem = _generate_key_pair()
        settings.PRIVATE_KEY_PATH.write_bytes(private_pem)
        settings.PUBLIC_KEY_PATH.write_bytes(public_pem)


def get_public_key_pem() -> str:
    """
    读取并返回 RSA 公钥的 PEM 编码字符串（供前端加密密码使用）。

    返回:
        PEM 格式的公钥字符串
    """
    return settings.PUBLIC_KEY_PATH.read_text()


def decrypt_password(encrypted_b64: str) -> str:
    """
    使用私钥解密经过 Base64 编码的密文，返回明文密码

    参数:
        encrypted_b64: Base64 编码的密文字符串

    返回:
        解密后的明文密码字符串
    """
    # 加载私钥（用于解密密文）: 从 PEM 文件中读取并解析 RSA 私钥，使用 cryptography 库解析为 RSA 私钥对象。
    private_key = serialization.load_pem_private_key(
        settings.PRIVATE_KEY_PATH.read_bytes(), password=None
    )

    # 将 Base64 编码的密文解码为字节串，以便使用私钥进行解密
    ciphertext = base64.b64decode(encrypted_b64)
    # 使用私钥解密密文，得到明文字节串
    plaintext = private_key.decrypt(ciphertext, padding=padding.PKCS1v15())
    # 将明文字节串解码为 UTF-8 字符串，得到明文密码
    return plaintext.decode("utf-8")


def create_access_token(subject: str) -> str:
    """
    创建 JWT 访问令牌，包含指定的主题和过期时间

    参数:
        subject: 令牌的主题（通常是用户标识）

    返回:
        JWT 访问令牌字符串
    """
    # 计算令牌过期时间
    expire = datetime.datetime.now(datetime.UTC) + datetime.timedelta(
        minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES
    )
    # 创建并返回 JWT 访问令牌
    return jwt.encode(
        {"sub": subject, "exp": expire}, settings.JWT_KEY, algorithm="HS256"
    )


def decode_access_token(token: str) -> dict:
    """
    解码并验证 JWT 访问令牌，返回包含 "sub" 和 "exp" 的字典

    参数:
        token: JWT 访问令牌字符串

    返回:
        解码后的令牌内容字典
    """
    # 尝试解码并验证 JWT 访问令牌，确保包含 "exp" 和 "sub" 字段
    try:
        return jwt.decode(
            token,
            settings.JWT_KEY,
            algorithms=["HS256"],
            options={"require": ["exp", "sub"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise ValueError("Token has expired") from exc
    except jwt.InvalidTokenError as exc:
        raise ValueError("Invalid token") from exc


ph = PasswordHasher()


def hash_password(plain: str) -> str:
    """
    Argon2 哈希密码: 慢哈希算法，适合安全存储密码，抗 GPU 破解能力强

    参数:
        plain: 明文密码字符串

    返回:
        Argon2 哈希后的密码字符串
    """
    return ph.hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    """
    Argon2 验证密码: 使用 Argon2 算法验证明文密码与哈希值是否匹配

    参数:
        plain: 明文密码字符串
        hashed: Argon2 哈希后的密码字符串

    返回:
        如果验证成功返回 True，否则返回 False
    """
    try:
        ph.verify(hashed, plain)
        return True
    except (VerifyMismatchError, InvalidHash):
        return False
