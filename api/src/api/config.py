import os
from pathlib import Path

# 项目根目录（相对于当前文件）
BASE_DIR = Path(__file__).resolve().parent.parent.parent

# token 有效期（分钟）
ACCESS_TOKEN_EXPIRE_MINUTES = 60

# jwt key
JWT_KEY = os.getenv("JWT_KEY", "123")

# 密钥存放目录及路径（相对于 BASE_DIR）
KEYS_DIR = BASE_DIR / ".keys"
PRIVATE_KEY_PATH = KEYS_DIR / "rsa_private.pem"
PUBLIC_KEY_PATH = KEYS_DIR / "rsa_public.pem"

# 验证码有效期（秒）
VERIFY_CODE_TTL_SECONDS = 300
