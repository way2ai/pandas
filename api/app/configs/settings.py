from pathlib import Path  # Path 是面向对象的文件路径工具，比拼接字符串路径更安全跨平台

from pydantic_settings import (  # BaseSettings 自动从环境变量和 .env 加载配置
    BaseSettings,
    SettingsConfigDict,
)

# __file__ 是当前文件路径；resolve() 转绝对路径；连续 .parent 向上找目录
# settings.py -> configs -> app -> api (BASE_DIR) -> pandas 项目根目录 (ROOT_DIR)
BASE_DIR = Path(__file__).resolve().parent.parent.parent
ROOT_DIR = BASE_DIR.parent


# 继承 BaseSettings：类属性会自动匹配 .env 里同名的环境变量（默认不区分大小写）
class Settings(BaseSettings):
    # model_config 是 Pydantic v2 的配置字典
    model_config = SettingsConfigDict(
        env_file=ROOT_DIR / ".env",  # 指定要读取的 .env 文件路径（项目根目录）
        env_file_encoding="utf-8",  # 防止中文注释乱码
        extra="ignore",  # 重要！.env 里有 POSTGRES_USER 等只给 Docker 用的字段，忽略多余字段不报错
    )

    # ---- 安全与认证配置（有默认值，也可以在 .env 覆盖）----
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    JWT_KEY: str = "dev-secret-change-in-prod"  # 建议写进 .env 覆盖
    VERIFY_CODE_TTL_SECONDS: int = 300

    # ---- 数据库与 Redis（必填或给本地默认值，对应 .env 里的同名键）----
    DATABASE_URL: str = (
        "postgresql+asyncpg://pandas:pandas_db_password@localhost:5432/pandas"
    )
    REDIS_URL: str = "redis://:pandas_redis_password@localhost:6379/0"

    # ---- LLM 默认配置（从 .env 读取，别再把真实 Key 写死在代码里）----
    LLM_API_KEY: str = ""
    LLM_BASE_URL: str = "https://api.openai.com/v1"
    LLM_DEFAULT_MODEL: str = "gpt-4o-mini"

    # @property 装饰器：把方法伪装成只读属性，访问 settings.KEYS_DIR 时动态计算，不用加括号 ()
    @property
    def KEYS_DIR(self) -> Path:
        return BASE_DIR / ".keys"

    # PRIVATE_KEY_PATH (私钥文件路径)
    @property
    def PRIVATE_KEY_PATH(self) -> Path:
        return self.KEYS_DIR / "private_key.pem"

    # PUBLIC_KEY_PATH (公钥文件路径)
    @property
    def PUBLIC_KEY_PATH(self) -> Path:
        return self.KEYS_DIR / "public_key.pem"


# 实例化全局唯一的配置对象（单例思想：启动时读一次 .env，全项目共用）
settings = Settings()
