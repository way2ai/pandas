import base64
import datetime

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHash, VerifyMismatchError
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from .src.api import config


def _generate_key_pair() -> tuple[bytes, bytes]:
    """
    生成一对 RSA 密钥对，返回私钥和公钥的 PEM 编码字节串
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
    加载现有的 RSA 密钥对，如果不存在则生成新的密钥对并保存
    """
    config.KEYS_DIR.mkdir(parents=True, exist_ok=True)
    if not (config.PRIVATE_KEY_PATH.exists() and config.PUBLIC_KEY_PATH.exists()):
        private_pem, public_pem = _generate_key_pair()
        config.PRIVATE_KEY_PATH.write_bytes(private_pem)
        config.PUBLIC_KEY_PATH.write_bytes(public_pem)


def get_public_key_pem() -> str:
    """
    获取公钥的 PEM 编码字符串
    """
    return config.PUBLIC_KEY_PATH.read_text()


def decrypt_password(encrypted_b64: str) -> str:
    """
    使用私钥解密经过 Base64 编码的密文，返回明文密码
    参数:
        encrypted_b64: Base64 编码的密文字符串
    返回:
        解密后的明文密码字符串
    """
    private_key = serialization.load_pem_private_key(
        config.PRIVATE_KEY_PATH.read_bytes(), password=None
    )
    ciphertext = base64.b64decode(encrypted_b64)
    plaintext = private_key.decrypt(ciphertext, padding=padding.PKCS1v15())
    return plaintext.decode("utf-8")


def create_access_token(subject: str) -> str:
    expire = datetime.datetime.now(datetime.UTC) + datetime.timedelta(
        minutes=config.ACCESS_TOKEN_EXPIRE_MINUTES
    )
    return jwt.encode(
        {"sub": subject, "exp": expire}, config.JWT_KEY, algorithm="HS256"
    )


def decode_access_token(token: str) -> dict:
    try:
        return jwt.decode(
            token,
            config.JWT_KEY,
            algorithms=["HS256"],
            options={"require": ["exp", "sub"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise ValueError("Token has expired") from exc
    except jwt.InvalidTokenError as exc:
        raise ValueError("Invalid token") from exc


ph = PasswordHasher()


def hash_password(plain: str) -> str:
    return ph.hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    try:
        ph.verify(hashed, plain)
        return True
    except (VerifyMismatchError, InvalidHash):
        return False
